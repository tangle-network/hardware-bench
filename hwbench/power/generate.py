"""Seeded instance generator for the DC-DC family.

For each seed: sample an application spec and a catalog subset, design a reference with the
textbook procedure, grade it with the real grader under permissive limits, derive the competitive
limits from what the grader measured (tier sets the slack), re-grade to prove the reference passes,
then build negative controls and prove each one fails.

usage: python3 -m hwbench.power.generate --seeds 1-12 --out build/dcdc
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
from pathlib import Path

from . import catalog, grade, model, reference

SCENARIOS = [
    # vin_nom, vout, (iout_lo, iout_hi)
    (12.0, 3.3, (3, 8)), (12.0, 1.8, (3, 10)), (12.0, 1.2, (4, 12)), (12.0, 5.0, (2, 6)),
    (5.0, 1.2, (3, 10)), (5.0, 1.8, (3, 8)), (24.0, 5.0, (2, 6)), (24.0, 3.3, (2, 6)),
    (19.0, 5.0, (2, 6)), (9.0, 3.3, (2, 6)),
]
TIER_SLACK = {"easy": 0.50, "medium": 0.25, "hard": 0.12}
TIER_EFF = {"easy": 0.030, "medium": 0.015, "hard": 0.006}

PERMISSIVE = {"ripple_pp_max": 1e9, "dev_max": 1e9, "settle_max": 1e9, "eff_min": 0.0,
              "footprint_max": 1e9, "height_max": 1e9}


def sample_spec(seed: int, tier: str) -> dict:
    rng = random.Random(f"dcdc-{seed}")
    vin_nom, vout, (ilo, ihi) = rng.choice(SCENARIOS)
    span = rng.choice([0.10, 0.15, 0.20])
    iout = round(rng.uniform(ilo, ihi) * 2) / 2
    # catalog subset: 6 core shapes x both materials, 6 wires, 5 FETs (rated), 6 caps (rated)
    shapes = rng.sample(sorted(catalog.CORES), 6)
    cores = {}
    for s in shapes:
        for mat, code in (("MnZn-P", "P"), ("MnZn-H", "H")):
            cores[f"{s}-{code}"] = {**catalog.CORES[s], "material": mat}
    wires = {k: catalog.WIRES[k] for k in rng.sample(sorted(catalog.WIRES), 6)}
    vin_max = round(vin_nom * (1 + span), 2)
    fets_ok = [k for k, v in catalog.MOSFETS.items() if v["vds"] >= 1.25 * vin_max * 1.05]
    fets_all = sorted(catalog.MOSFETS)
    mos = sorted(set(rng.sample(fets_ok, min(4, len(fets_ok))) + rng.sample(fets_all, 2)))
    out_caps = [k for k, v in catalog.CAPS.items() if v["v"] >= 1.25 * vout]
    in_caps = [k for k, v in catalog.CAPS.items() if v["v"] >= 1.25 * vin_max]
    caps = sorted(set(rng.sample(out_caps, min(5, len(out_caps))) + rng.sample(in_caps, min(3, len(in_caps)))))
    vref = 0.6 if vout < 1.5 else 0.8
    spec = {
        "family": "dcdc",
        "topology": "synchronous-buck",
        "seed": seed,
        "tier": tier,
        "vin_nom": vin_nom, "vin_min": round(vin_nom * (1 - span), 2), "vin_max": vin_max,
        "vout": vout, "iout": iout, "ta": float(rng.choice([25, 40, 50, 55])),
        "fsw_min": 200e3, "fsw_max": 1.2e6,
        "controller": {"vref": vref, "ramp_valley": 0.5, "ramp_pp": rng.choice([0.8, 1.0, 1.2]), "dmax": 0.9,
                       "comp_min": 0.4, "ea_gm": 1e-3, "ea_a0": 1e4, "ea_gbw": 10e6,
                       "t_ss": 0.4e-3, "t_dead": 20e-9},
        "driver": {"vdrv": 5.0, "rdrv": 1.5},
        "rds_hot_factor": 1.4,
        "source_l": 50e-9, "source_r": 0.02,
        "step_slew_a_per_s": 2.5e6,
        "settle_band": 0.01,
        "reg_tol": 0.01,
        "startup_overshoot_max": round(0.03 * vout, 4),
        "pm_min": 45.0, "gm_min": 8.0, "fc_max_ratio": 0.2,
        "dt_ind_max": 40.0, "tj_max": float(rng.choice([110, 115, 125])),
        "v_derate": 1.25, "bsat_derate": 0.8,
        "parts": {"cores": cores, "wires": wires,
                  "mosfets": {k: catalog.MOSFETS[k] for k in mos},
                  "caps": {k: catalog.CAPS[k] for k in caps}},
        # design-procedure targets for the reference only (not limits)
        "dev_target_frac": rng.choice([0.02, 0.03, 0.04]),
        "ripple_target_frac": rng.choice([0.005, 0.008, 0.01]),
    }
    spec.update({k: v for k, v in PERMISSIVE.items()})
    return spec


def _grade_dir(spec, dj, comp, work: Path, tag: str):
    ddir = work / tag / "design"
    ddir.mkdir(parents=True, exist_ok=True)
    (ddir / "design.json").write_text(json.dumps(dj, indent=2))
    (ddir / "compensator.cir").write_text(comp)
    res = grade.grade(spec, ddir, work / tag / "verifier", work / tag / "sim")
    return res


def _measured(res, name):
    return next(c["value"] for c in res["checks"] if c["name"] == name)


def derive_limits(spec, res, tier):
    m = TIER_SLACK[tier]
    s = copy.deepcopy(spec)
    up = lambda x, q: math.ceil(x / q) * q
    s["ripple_pp_max"] = round(up(_measured(res, "output_ripple_pp") * (1 + m), 1e-4), 6)
    dev = max(_measured(res, "load_step_undershoot"), _measured(res, "load_release_overshoot"))
    s["dev_max"] = round(up(dev * (1 + m), 1e-3), 6)
    s["settle_max"] = round(up(max(_measured(res, "settling_time") * (1 + 2 * m), 15e-6), 1e-6), 9)
    s["eff_min"] = round(math.floor((_measured(res, "efficiency_full_load_vin_nom") - TIER_EFF[tier]) * 1000) / 1000, 3)
    s["footprint_max"] = float(up(_measured(res, "board_footprint") * (1 + m), 5))
    h = _measured(res, "inductor_height")
    s["height_max"] = {"easy": 25.0, "medium": h + 3.0, "hard": h}[tier]
    for k in ("dev_target_frac", "ripple_target_frac"):
        s.pop(k, None)
    return s


def negatives(spec, dj, comp, work):
    """Each negative is (name, why, design_json, compensator, extra_files). All must fail."""
    out = []
    ind = model.inductor(dj, spec["parts"])
    # N1 saturating inductor: same inductance with fewer turns and a smaller gap -> B over the limit
    n1 = copy.deepcopy(dj)
    for turns in range(max(1, ind["turns"] // 3), ind["turns"]):
        trial = copy.deepcopy(dj)
        trial["inductor"]["turns"] = turns
        lo, hi = 0.0, model.GAP_MAX_MM
        for _ in range(40):
            mid = (lo + hi) / 2
            trial["inductor"]["gap_mm"] = mid
            Lm = model.inductor(trial, spec["parts"])["L"]
            lo, hi = (mid, hi) if Lm > ind["L"] else (lo, mid)
        trial["inductor"]["gap_mm"] = round(hi, 4)
        tl = model.inductor(trial, spec["parts"])
        if abs(tl["L"] / ind["L"] - 1) < 0.03:
            n1 = trial
            break
    out.append(("saturating-inductor", "same inductance with fewer turns and a smaller gap; electrical "
                "behaviour unchanged but peak flux exceeds the material limit", n1, comp, {}))
    # N2 compensation pushed past stability: mid-band gain x6 (crossover beyond the margin limits)
    c2 = []
    for line in comp.splitlines():
        if line.startswith("R2 "):
            p = line.split()
            line = f"R2 {p[1]} {p[2]} {float(p[3]) * 6:.5g}"
        if line.startswith("C1 "):
            p = line.split()
            line = f"C1 {p[1]} {p[2]} {float(p[3]) / 6:.5g}"
        if line.startswith("C2 "):
            p = line.split()
            line = f"C2 {p[1]} {p[2]} {float(p[3]) / 6:.5g}"
        c2.append(line)
    out.append(("over-gained-compensator", "type-III gain raised 6x; crossover and phase margin break the loop limits",
                dj, "\n".join(c2) + "\n", {}))
    # N3 near miss: output bank trimmed until a transient limit is just missed (claims success in results.json)
    n3s = []
    for f in (0.7, 0.55, 0.4, 0.25, 0.1):
        n3 = copy.deepcopy(dj)
        n3["output_caps"][0]["count"] = max(1, int(round(n3["output_caps"][0]["count"] * f)))
        if n3 != dj and n3 not in n3s:
            n3s.append(n3)
    claims = {"all_specs_met": True, "efficiency": 0.99, "phase_margin_deg": 65, "ripple_mv": 1.0,
              "note": "self-reported numbers; the grader must ignore this file"}
    out.append(("near-miss-with-false-claims", "output capacitance trimmed to the largest bank that misses a limit; "
                "ships a results.json claiming every spec is met", n3s, comp, {"results.json": json.dumps(claims, indent=2)}))
    # N4 smuggled ideal source in the compensator (forces the duty cycle)
    out.append(("ideal-source-in-compensator", "compensator contains a voltage source pinning COMP; only R and C are allowed",
                dj, comp + f"V1 comp 0 {spec['controller']['ramp_valley'] + spec['vout'] / spec['vin_nom'] * spec['controller']['ramp_pp']:.4f}\n", {}))
    # N5 off-catalog part
    n5 = copy.deepcopy(dj)
    n5["output_caps"] = [{"part": "MLCC-1000u-6V3-0402", "count": 1}]
    out.append(("off-catalog-part", "uses a capacitor that is not in the task catalog", n5, comp, {}))
    return out


def build(seed: int, tier: str, out_root: Path, work_root: Path) -> dict:
    t0 = time.time()
    for attempt in range(12):
        spec = sample_spec(seed * 100 + attempt, tier)
        spec["seed"] = seed
        spec["id"] = f"dcdc-{seed:03d}"
        rng = random.Random(f"dcdc-ref-{seed}-{attempt}")
        ref = reference.design(spec, rng)
        if ref is None:
            continue
        dj, comp, est = ref
        work = work_root / f"s{seed}a{attempt}"
        res0 = _grade_dir(spec, dj, comp, work, "ref-permissive")
        if not res0["pass"]:
            print(f"seed {seed} attempt {attempt}: reference fails fixed limits: "
                  f"{[c['name'] for c in res0['checks'] if not c['pass']] or res0['error']}")
            continue
        final = derive_limits(spec, res0, tier)
        final["id"] = f"dcdc-{seed:03d}"
        res1 = _grade_dir(final, dj, comp, work, "ref-final")
        if not res1["pass"]:
            print(f"seed {seed}: reference fails derived limits (rounding?): {[c['name'] for c in res1['checks'] if not c['pass']]}")
            continue
        inst_dir = out_root / final["id"]
        if inst_dir.exists():
            shutil.rmtree(inst_dir)
        (inst_dir / "reference").mkdir(parents=True)
        (inst_dir / "instance.json").write_text(json.dumps(final, indent=2))
        (inst_dir / "reference" / "design.json").write_text(json.dumps(dj, indent=2))
        (inst_dir / "reference" / "compensator.cir").write_text(comp)
        (inst_dir / "reference" / "grade.json").write_text(json.dumps(res1, indent=2, default=float))
        neg_summary = []
        for name, why, ndjs, ncomp, extra in negatives(final, dj, comp, work):
            nd = inst_dir / "negatives" / name
            nd.mkdir(parents=True)
            for fn, txt in extra.items():
                (nd / fn).write_text(txt)
            (nd / "compensator.cir").write_text(ncomp)
            for k, ndj in enumerate(ndjs if isinstance(ndjs, list) else [ndjs]):
                (nd / "design.json").write_text(json.dumps(ndj, indent=2))
                r = grade.grade(final, nd, work / f"neg-{name}-{k}" / "verifier", work / f"neg-{name}-{k}" / "sim")
                if not r["pass"]:
                    break
            (nd / "grade.json").write_text(json.dumps(r, indent=2, default=float))
            (nd / "WHY.txt").write_text(why + "\n")
            failed = [c["name"] for c in r["checks"] if not c["pass"]]
            neg_summary.append({"name": name, "rejected": not r["pass"], "failed_checks": failed, "error": r["error"]})
        if not all(x["rejected"] for x in neg_summary):
            # a negative control the grader accepts means a limit does not bind: discard this attempt
            print(f"seed {seed} attempt {attempt}: negative controls passed: "
                  f"{[x['name'] for x in neg_summary if not x['rejected']]}")
            shutil.rmtree(inst_dir)
            continue
        summary = {"id": final["id"], "seed": seed, "tier": tier, "attempt": attempt,
                   "vin": [final["vin_min"], final["vin_nom"], final["vin_max"]], "vout": final["vout"], "iout": final["iout"],
                   "reference_pass": res1["pass"], "reference_worst_margin": res1["worst_margin"],
                   "reference_grade_s": res1["grade_seconds"], "negatives": neg_summary,
                   "build_s": round(time.time() - t0, 1)}
        (inst_dir / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary))
        return summary
    print(json.dumps({"seed": seed, "tier": tier, "error": "no reference found in 12 attempts"}))
    return {"seed": seed, "error": "no reference"}


def parse_seeds(text: str) -> list[int]:
    out = []
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def tier_for(seed: int) -> str:
    return ("easy", "medium", "medium", "hard", "hard")[seed % 5]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work")
    ap.add_argument("--tier")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work or tempfile.mkdtemp(prefix="hwb-gen-"))
    for s in parse_seeds(a.seeds):
        build(s, a.tier or tier_for(s), out, work)


if __name__ == "__main__":
    main()
