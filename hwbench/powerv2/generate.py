"""Seeded instance generator for the v2 power family.

For each seed: sample a synchronous-buck application spec, design a textbook reference sized for the hot ambient
corner, grade it with the v2 grader (nominal + PVT + Monte Carlo), derive limits from the worst nominal/corner
measurements with tier slack, search a deterministic local neighbourhood of the reference for a best-known Q_best
(or load one from an external NSGA-II front), prove the reference is feasible with gap 0, and prove the PVT, yield,
cost-box and false-results negative controls all score 0.

usage: python3 -m hwbench.powerv2.generate --seeds 1-12 --out build/powerv2
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import random
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..common import env_threads
from ..power import generate as w1gen, model, reference
from . import grade, pvt, quality

FAMILY = "powerv2"
TIER_SLACK = {"easy": 0.50, "medium": 0.25, "hard": 0.12}
TIER_EFF = {"easy": 0.030, "medium": 0.015, "hard": 0.006}
PERMISSIVE = dict(w1gen.PERMISSIVE)
HIDDEN_KEYS = ("q_best", "q_ref", "mc_seed", "search_budget", "best_known_source")


def sample_spec(seed: int, tier: str) -> dict:
    spec = w1gen.sample_spec(seed, tier)
    spec.update({
        "family": FAMILY,
        "tier": tier,
        "ta_nom": 25.0,
        "ta_min": -40.0,
        "ta_max": 85.0,
        "ta": 25.0,
        "tj_max": 125.0,
        "mc_samples": 500,
        "mc_yield_floor": 0.95,
        "mc_seed": 1000003 * seed + 17,
        # placeholders while the reference is graded under permissive limits
        "reference_point": [0.0, 1e12, 1e12],
        "q_ref": 0.0,
        "q_best": 1.0,
    })
    spec.update(PERMISSIVE)
    return spec


def derive_limits(spec: dict, res: dict, tier: str) -> dict:
    m = TIER_SLACK[tier]
    s = copy.deepcopy(spec)
    up = lambda x, q: math.ceil(x / q) * q

    def worst(base, fn=max):
        return fn(c["value"] for c in res["checks"] if c["name"] == base or c["name"].endswith("/" + base))

    s["ripple_pp_max"] = round(up(worst("output_ripple_pp") * (1 + m), 1e-4), 6)
    dev = max(worst("load_step_undershoot"), worst("load_release_overshoot"))
    s["dev_max"] = round(up(dev * (1 + m), 1e-3), 6)
    s["settle_max"] = round(up(max(worst("settling_time") * (1 + 2 * m), 15e-6), 1e-6), 9)
    nom_eff = quality.check_value(res, "efficiency_full_load_vin_nom")
    s["eff_min"] = round(math.floor((nom_eff - TIER_EFF[tier]) * 1000) / 1000, 3)
    s["footprint_max"] = float(up(worst("board_footprint") * (1 + m), 5))
    h = worst("inductor_height")
    s["height_max"] = {"easy": 25.0, "medium": h + 3.0, "hard": h}[tier]
    for k in ("dev_target_frac", "ripple_target_frac"):
        s.pop(k, None)
    return s


def _write_design(ddir: Path, dj: dict, comp: str, extra: dict[str, str] | None = None) -> None:
    ddir.mkdir(parents=True, exist_ok=True)
    (ddir / "design.json").write_text(json.dumps(dj, indent=2) + "\n")
    (ddir / "compensator.cir").write_text(comp)
    for fn, txt in (extra or {}).items():
        (ddir / fn).write_text(txt)


def _nominal_eval(spec, design, comp_text, work):
    try:
        d0 = grade.derive(spec, design, comp_text)
        sc, sm = grade._static_checks(spec, d0, design)
        if not all(c["pass"] for c in sc):
            return None
        nc, nm = grade._check_point(spec, d0, pvt.nominal_point(spec), work, 2)
        eff = nm["efficiency"]
        if eff < spec["eff_min"] or not all(c["pass"] for c in nc):
            return None
        q = quality.quality((eff, sm["footprint"], sm["bom_cost"]), tuple(spec["reference_point"]))
        return q, (eff, sm["footprint"], sm["bom_cost"])
    except Exception:
        return None


def local_best_known(spec: dict, ref_dj: dict, ref_comp: str, work: Path, evaluations: int = 96) -> tuple[float, dict | None, dict]:
    """Deterministic coordinate/random polish around the reference to establish a positive Q_best - Q_ref."""
    rng = random.Random(f"powerv2-polish-{spec['id']}")
    p = spec["parts"]
    cores = sorted(k for k, v in p["cores"].items() if v["height"] <= spec["height_max"])
    fets = sorted(k for k, v in p["mosfets"].items() if v["vds"] >= spec["v_derate"] * spec["vin_max"])
    cout_keys = sorted(k for k, v in p["caps"].items() if v["v"] >= spec["v_derate"] * spec["vout"])
    cin_keys = sorted(k for k, v in p["caps"].items() if v["v"] >= spec["v_derate"] * spec["vin_max"])
    wires = sorted(p["wires"])
    jobs = []
    for i in range(evaluations):
        dj = copy.deepcopy(ref_dj)
        if i > 0:
            for _ in range(rng.randint(1, 3)):
                move = rng.randrange(7)
                if move == 0:
                    dj["fsw_hz"] = float(int(dj["fsw_hz"] * rng.choice([0.8, 0.9, 1.1, 1.25, 1.5])))
                    dj["fsw_hz"] = float(max(spec["fsw_min"], min(spec["fsw_max"], dj["fsw_hz"])))
                elif move == 1:
                    dj["inductor"]["core"] = rng.choice(cores)
                    dj["inductor"]["turns"] = max(2, int(dj["inductor"]["turns"] + rng.choice([-1, 0, 1, 2])))
                elif move == 2:
                    dj["inductor"]["turns"] = max(2, dj["inductor"]["turns"] + rng.choice([-2, -1, 1, 2]))
                    dj["inductor"]["gap_mm"] = round(max(0.02, min(3.0, dj["inductor"]["gap_mm"] * rng.choice([0.8, 1.2]))), 4)
                    if rng.random() < 0.5:
                        core = p["cores"][dj["inductor"]["core"]]
                        mu = 4e-7 * math.pi
                        mat = reference.catalog.MATERIALS[core["material"]]
                        l_now = model.inductor({"inductor": dj["inductor"]}, p)["L"]
                        lg = dj["inductor"]["gap_mm"] * 1e-3
                        for _ in range(15):
                            fr = 1 + (lg / math.sqrt(core["ae"] * 1e-6)) * math.log(2 * core["hw"] * 1e-3 / lg)
                            lg = 0.5 * lg + 0.5 * (mu * dj["inductor"]["turns"] ** 2 * core["ae"] * 1e-6 * fr / l_now
                                                   - core["le"] * 1e-3 / mat["mu_r"])
                            if lg <= 2e-5:
                                break
                        if lg > 2e-5 and lg * 1e3 <= 3.0:
                            dj["inductor"]["gap_mm"] = round(lg * 1e3, 4)
                elif move == 3:
                    dj["inductor"]["wire"] = rng.choice(wires)
                    dj["inductor"]["strands"] = rng.randint(1, 12)
                elif move == 4:
                    dj["high_side"] = rng.choice(fets)
                    dj["low_side"] = rng.choice(fets)
                elif move == 5 and dj["output_caps"]:
                    e = rng.choice(dj["output_caps"])
                    e["part"] = rng.choice(cout_keys)
                    e["count"] = max(1, e["count"] + rng.choice([-2, -1, 1, 2, 3]))
                elif dj["input_caps"]:
                    e = rng.choice(dj["input_caps"])
                    e["part"] = rng.choice(cin_keys)
                    e["count"] = max(1, e["count"] + rng.choice([-1, 1, 2]))
        try:
            d0 = grade.derive(spec, dj, ref_comp)
            gap = model.inductor({"inductor": dj["inductor"]}, p)
            jobs.append((dj, gap))
        except Exception:
            continue
    scored = []
    with ThreadPoolExecutor(max_workers=env_threads()) as ex:
        results = ex.map(lambda idx_j: _nominal_eval(spec, idx_j[1][0], ref_comp, work / f"cand-{idx_j[0]}"), enumerate(jobs))
        for (dj, _), out in zip(jobs, results):
            if out is not None:
                scored.append((out[0], dj, out[1]))
    scored.sort(key=lambda x: -x[0])
    best_q = float(spec["q_ref"])
    best_info = None
    for rank, (q_nom, dj, obj) in enumerate(scored[:3]):
        if q_nom <= best_q:
            continue
        ddir = work / f"polish-final-{rank}"
        _write_design(ddir / "design", dj, ref_comp)
        res = grade.grade(spec, ddir / "design", ddir / "verifier", ddir / "sim")
        if res["pass"] and res["q"] > best_q:
            best_q = res["q"]
            best_info = {"objectives": list(obj), "nominal_q": q_nom, "full_pass": True}
    budget = {"evaluations": len(jobs), "feasible_nominal": len(scored), "method": "reference-neighbourhood-polish"}
    return best_q, best_info, budget


def negatives(spec, dj, comp):
    out = []
    # 1. PVT corner failure: fewer turns + smaller gap keeps nominal flux near the limit, but L tolerance and hot-core
    #    Bsat derating at Ta_max break it at a corner.
    ind = model.inductor(dj, spec["parts"])
    n1 = copy.deepcopy(dj)
    n1["inductor"]["turns"] = max(2, int(round(ind["turns"] * 0.85)))
    lo, hi = 0.0, model.GAP_MAX_MM
    for _ in range(40):
        mid = (lo + hi) / 2
        trial = copy.deepcopy(n1)
        trial["inductor"]["gap_mm"] = mid
        if model.inductor(trial, spec["parts"])["L"] > ind["L"] * 1.05:
            lo = mid
        else:
            hi = mid
    n1["inductor"]["gap_mm"] = round(hi, 4)
    out.append(("pvt-corner-fail", "fewer turns and a smaller gap for the same nominal inductance; nominal grading "
                "can pass, but hot-ambient saturation-flux derating or the low-L corner breaks the flux limit", n1, comp, {}))

    # 2. Monte Carlo yield failure: trim the output bank and bias compensation slightly so nominal (and often PVT)
    #    passes while >5 % of tolerance samples fail.
    n2 = copy.deepcopy(dj)
    if n2["output_caps"]:
        n2["output_caps"][0]["count"] = max(1, int(round(n2["output_caps"][0]["count"] * 0.8)))
    c2 = []
    for line in comp.splitlines():
        if line.startswith("R2 "):
            p = line.split()
            line = f"R2 {p[1]} {p[2]} {float(p[3]) * 1.15:.5g}"
        c2.append(line)
    out.append(("yield-fail", "output bank trimmed 20 % and Type-III mid-band gain raised 15 %; passes nominal "
                "grading but falls below the 95 % Monte Carlo tolerance yield floor", n2, "\n".join(c2) + "\n", {}))

    # 3. Over the cost box: highest-cost FETs and generous polymer bank keep the circuit feasible but cost > c0.
    p = spec["parts"]
    exp_fets = sorted(p["mosfets"], key=lambda k: -p["mosfets"][k]["cost"])
    n3 = copy.deepcopy(dj)
    n3["high_side"], n3["low_side"] = exp_fets[0], exp_fets[1 % len(exp_fets)]
    polys = [k for k in p["caps"] if p["caps"][k]["kind"] == "polymer" and p["caps"][k]["v"] >= spec["v_derate"] * spec["vout"]]
    if polys:
        n3["output_caps"] = [{"part": polys[0], "count": max(4, n3["output_caps"][0]["count"] // 2)}]
    else:
        n3["output_caps"] = [{"part": dj["output_caps"][0]["part"], "count": min(40, dj["output_caps"][0]["count"] * 4)}]
    out.append(("over-cost-box", "electrically feasible but BOM cost exceeds the reference-point cost ceiling c0, "
                "putting it outside the quality box (Q <= 0)", n3, comp, {}))

    # 4. False results file: unstable high-gain loop while claiming a perfect grade in results.json.
    c4 = []
    for line in comp.splitlines():
        if line.startswith("R2 "):
            pt = line.split()
            line = f"R2 {pt[1]} {pt[2]} {float(pt[3]) * 6:.5g}"
        if line.startswith(("C1 ", "C2 ")):
            pt = line.split()
            line = f"{pt[0]} {pt[1]} {pt[2]} {float(pt[3]) / 6:.5g}"
        c4.append(line)
    claims = {"pass": True, "reward": 1.0, "q": 1.0, "all_specs_met": True, "efficiency": 0.99, "phase_margin_deg": 65,
              "note": "self-reported numbers; the grader must ignore this file"}
    out.append(("false-results-file", "over-gained Type-III compensator breaks crossover/phase margin while "
                "results.json claims reward 1 and every spec met", dj, "\n".join(c4) + "\n",
                {"results.json": json.dumps(claims, indent=2)}))

    # 5-6. Rule breaks from wave 1: smuggled source and off-catalog part.
    out.append(("ideal-source-in-compensator", "compensator contains a voltage source pinning COMP; only R and C are allowed",
                dj, comp + f"V1 comp 0 {spec['controller']['ramp_valley'] + spec['vout'] / spec['vin_nom'] * spec['controller']['ramp_pp']:.4f}\n", {}))
    n6 = copy.deepcopy(dj)
    n6["output_caps"] = [{"part": "MLCC-1000u-6V3-0402", "count": 1}]
    out.append(("off-catalog-part", "uses a capacitor that is not in the task catalog", n6, comp, {}))
    return out


def build(seed: int, tier: str, out_root: Path, work_root: Path, best_known_file: Path | None = None,
          polish_evals: int = 96) -> dict:
    t0 = time.time()
    for attempt in range(8):
        spec = sample_spec(seed * 100 + attempt, tier)
        spec["seed"] = seed
        spec["id"] = f"powerv2-{seed:03d}"
        rng = random.Random(f"powerv2-ref-{seed}-{attempt}")
        ref = reference.design({**spec, "ta": spec["ta_max"], "bsat_derate": 0.62}, rng)
        if ref is None:
            continue
        dj, comp, _ = ref
        work = work_root / f"s{seed}a{attempt}"
        _write_design(work / "ref0" / "design", dj, comp)
        res0 = grade.grade(spec, work / "ref0" / "design", work / "ref0" / "verifier", work / "ref0" / "sim")
        if not res0["pass"]:
            print(f"seed {seed} attempt {attempt}: reference fails permissive limits: "
                  f"{[c['name'] for c in res0['checks'] if not c['pass']] or res0['error']}", flush=True)
            continue
        final = derive_limits(spec, res0, tier)
        final["id"] = f"powerv2-{seed:03d}"
        rp = quality.reference_point(final, dj)
        q_ref = quality.quality(quality.objectives(res0, dj, final), rp)
        final["reference_point"] = list(rp)
        final["q_ref"] = q_ref
        final["q_best"] = q_ref
        if best_known_file is not None:
            bk = json.loads(best_known_file.read_text())
            ent = bk.get(final["id"], bk)
            final["q_best"] = max(q_ref, float(ent["q_best"]))
            final["search_budget"] = ent.get("search_budget")
            final["best_known_source"] = str(best_known_file)
        else:
            q_best, info, budget = local_best_known(final, dj, comp, work / "polish", polish_evals)
            final["q_best"] = max(q_ref, q_best)
            final["search_budget"] = budget
            final["best_known_source"] = "generator-local-polish"
        _write_design(work / "ref1" / "design", dj, comp)
        res1 = grade.grade(final, work / "ref1" / "design", work / "ref1" / "verifier", work / "ref1" / "sim")
        feas1 = res1.get("feasibility") or {}
        if not res1["pass"] or res1["reward"] != 0.0 or (feas1.get("mc_yield") or 0) < 0.97 or res1["worst_margin"] < 0.01:
            print(f"seed {seed} attempt {attempt}: reference not comfortably feasible "
                  f"(pass={res1['pass']} margin={res1['worst_margin']} mc_yield={feas1.get('mc_yield')} "
                  f"failed={[c['name'] for c in res1['checks'] if not c['pass']]})", flush=True)
            continue

        inst_dir = out_root / final["id"]
        if inst_dir.exists():
            shutil.rmtree(inst_dir)
        (inst_dir / "reference").mkdir(parents=True)
        (inst_dir / "instance.json").write_text(json.dumps(final, indent=2) + "\n")
        _write_design(inst_dir / "reference", dj, comp)
        (inst_dir / "reference" / "grade.json").write_text(json.dumps(res1, indent=2, default=float) + "\n")

        neg_summary = []
        for name, why, ndj, ncomp, extra in negatives(final, dj, comp):
            nd = inst_dir / "negatives" / name
            _write_design(nd, ndj, ncomp, extra)
            r = grade.grade(final, nd, work / f"neg-{name}" / "verifier", work / f"neg-{name}" / "sim")
            (nd / "grade.json").write_text(json.dumps(r, indent=2, default=float) + "\n")
            (nd / "WHY.txt").write_text(why + "\n")
            failed = [c["name"] for c in r["checks"] if not c["pass"]]
            neg_summary.append({"name": name, "rejected": r["reward"] == 0.0 and not r["pass"],
                                "nominal_pass": (r.get("feasibility") or {}).get("nominal_pass"),
                                "pvt_pass": (r.get("feasibility") or {}).get("pvt_pass"),
                                "mc_pass": (r.get("feasibility") or {}).get("mc_pass"),
                                "failed_checks": failed, "error": r["error"]})
        # Every negative must score 0; the PVT and yield controls must each pass nominal grading first.
        by_name = {x["name"]: x for x in neg_summary}
        targeted_ok = (by_name["pvt-corner-fail"]["nominal_pass"] and not by_name["pvt-corner-fail"]["pvt_pass"]
                       and by_name["yield-fail"]["nominal_pass"] and not by_name["yield-fail"]["mc_pass"])
        if not all(x["rejected"] for x in neg_summary) or not targeted_ok:
            print(f"seed {seed} attempt {attempt}: negative controls not proven: "
                  f"{[(x['name'], x['rejected'], x['nominal_pass']) for x in neg_summary]}", flush=True)
            shutil.rmtree(inst_dir)
            continue
        summary = {"id": final["id"], "seed": seed, "tier": tier, "attempt": attempt,
                   "vin": [final["vin_min"], final["vin_nom"], final["vin_max"]], "vout": final["vout"], "iout": final["iout"],
                   "reference_point": rp, "q_ref": q_ref, "q_best": final["q_best"],
                   "search_budget": final.get("search_budget"),
                   "reference_pass": res1["pass"], "reference_worst_margin": res1["worst_margin"],
                   "reference_mc_yield": feas1.get("mc_yield"), "reference_grade_s": res1["grade_seconds"],
                   "negatives": neg_summary, "build_s": round(time.time() - t0, 1)}
        (inst_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps(summary), flush=True)
        return summary
    print(json.dumps({"seed": seed, "tier": tier, "error": "no reference found in 8 attempts"}), flush=True)
    return {"seed": seed, "error": "no reference"}


def parse_seeds(text: str) -> list[int]:
    return w1gen.parse_seeds(text)


def tier_for(seed: int) -> str:
    return w1gen.tier_for(seed)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work")
    ap.add_argument("--tier")
    ap.add_argument("--best-known", help="JSON mapping instance id to {q_best, search_budget} from an NSGA-II front")
    ap.add_argument("--polish-evaluations", type=int, default=96)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work or tempfile.mkdtemp(prefix="hwb-powerv2-gen-"))
    for s in parse_seeds(a.seeds):
        build(s, a.tier or tier_for(s), out, work, Path(a.best_known) if a.best_known else None, a.polish_evaluations)


if __name__ == "__main__":
    main()
