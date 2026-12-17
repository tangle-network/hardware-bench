"""Seeded generator for the v2 RF inverse-design family.

Draws fresh seeds (dev range 101-112; wave 1 used 1-14), synthesises the wave-1 textbook reference, measures its
decay timestep count, derives the nominal S-parameter mask with tier slack, then grades with the v2 grader (nominal
+ 4 substrate/etch corners + 2x planar mesh check). Q_best comes from an external GA search file (--best-known) or a
small local section-length mutation polish around the reference.

usage: python3 -m hwbench.rfv2.generate --seeds 101-112 --out build/rfv2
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

from ..rf import generate as w1gen, grade as w1grade, reference, sim
from . import grade, robust

HIDDEN_KEYS = ("q_best", "search_budget", "best_known_source")
# One refinement step in x/y halves the cell width (4x board-plane cells); allow the tier's RL slack in dB.
TIER = {k: {**v, "mesh_slack_db": v["rl"]} for k, v in w1gen.TIER.items()}
ATTEMPTS = 5


def _write_layout(d: Path, rects, extra: dict | None = None):
    w1gen.write_layout(d, rects, extra)


def _nominal_pass(checks: list[dict]) -> bool:
    return all(c["pass"] for c in checks if not c["name"].startswith(("corner_", "mesh_")))


def local_best_known(spec: dict, placed: dict, work: Path, candidates: int = 6) -> tuple[float, dict]:
    """Small deterministic local search over coupled/resonant section lengths (+-1..2 cells)."""
    rng = random.Random(f"rfv2-polish-{spec['id']}")
    sc = placed["stretch_cols"]
    tried = []
    for _ in range(candidates):
        cols = rng.sample(sc, min(len(sc), rng.choice([1, 2])))
        sign = rng.choice([-1, 1])
        rects = w1gen.stretched(placed, cols, sign)
        if rects is not None and rects not in tried:
            tried.append(rects)
    best_q = float(spec["q_ref"])
    best_info = {"candidates": 0}
    for i, rects in enumerate(tried):
        ddir = work / f"cand-{i}"
        _write_layout(ddir, rects)
        try:
            lay = sim.load_layout(spec, ddir)
            checks, meas, _ = grade.evaluate(spec, lay, ddir, work / f"cand-{i}-sim", corners=False, mesh=False)
            if _nominal_pass(checks) and meas["q_margin_db"] > best_q:
                best_q = meas["q_margin_db"]
                best_info = {"rects": rects, "nominal_q": best_q}
        except Exception:
            continue
    best_info["candidates"] = len(tried)
    if best_info.get("rects") is not None:
        ddir = work / "polish-best"
        _write_layout(ddir, best_info.pop("rects"))
        res = grade.grade(spec, ddir, work / "polish-best-verifier", work / "polish-best-sim")
        if not res["pass"]:
            best_q = float(spec["q_ref"])
            best_info = {"candidates": len(tried), "full_pass": False}
        else:
            best_info["full_pass"] = True
    return best_q, best_info


def build(seed: int, tier: str, out_root: Path, work_root: Path, best_known_file: Path | None = None) -> dict:
    t0 = time.time()
    for attempt in range(ATTEMPTS):
        job = w1gen.sample(seed, attempt, tier)
        ref = reference.bandpass(job, w1gen.GRID_MM) if job["kind"] == "bandpass" else reference.lowpass(job, w1gen.GRID_MM)
        placed = reference.place(ref, TIER[tier]["margin"], TIER[tier]["extra"])
        spec = w1gen.build_spec(seed, tier, job, placed)
        spec.update({"family": "rfv2", "id": f"rfv2-{seed:03d}", "er_tol_frac": robust.ER_TOL,
                     "h_tol_frac": robust.H_TOL, "mesh_slack_db": TIER[tier]["mesh_slack_db"],
                     "seed_range": {"dev": [101, 112], "held_out": [1000, 9999]}, "q_ref": 0.0, "q_best": 1.0})
        work = work_root / f"s{seed}a{attempt}"
        refdir = work / "reference"
        _write_layout(refdir, placed["rects"])
        res0 = w1grade.grade(spec, refdir, work / "ref-permissive", work / "ref-permissive-sim")
        if res0["error"]:
            print(f"seed {seed} attempt {attempt}: reference did not simulate: {res0['error']}", flush=True)
            continue
        decay_steps = res0["_sparams"]["stats"].get("timesteps")
        if not decay_steps:
            print(f"seed {seed} attempt {attempt}: openEMS did not report its timestep count", flush=True)
            continue
        pre, info = w1gen.derive_limits(spec, job, res0["_sparams"], tier)
        if pre is None:
            print(f"seed {seed} attempt {attempt}: reference unsuitable: {info}", flush=True)
            continue
        spec["sim"]["end_criteria"] = 0.0
        spec["sim"]["max_timesteps"] = int(math.ceil(decay_steps * w1gen.RUN_LENGTH_FACTOR / 500.0) * 500)
        spec["sim"]["reference_decay_timesteps"] = int(decay_steps)
        res0 = w1grade.grade(spec, refdir, work / "ref-fixed", work / "ref-fixed-sim")
        if res0["error"]:
            print(f"seed {seed} attempt {attempt}: fixed-length reference run failed: {res0['error']}", flush=True)
            continue
        final, info = w1gen.derive_limits(spec, job, res0["_sparams"], tier)
        if final is None:
            print(f"seed {seed} attempt {attempt}: reference unsuitable: {info}", flush=True)
            continue
        final["sim"]["threads"] = int(spec["sim"]["threads"])
        final["q_ref"] = 0.0
        final["q_best"] = 1.0
        res1 = grade.grade(final, refdir, work / "ref-v2", work / "ref-v2-sim")
        if not res1["pass"] or res1["q"] < 0.25:
            print(f"seed {seed} attempt {attempt}: v2 reference not comfortably feasible "
                  f"(pass={res1['pass']} q={res1['q']} failed={[c['name'] for c in res1['checks'] if not c['pass']]})", flush=True)
            continue
        final["q_ref"] = res1["q"]
        if best_known_file is not None:
            bk = json.loads(best_known_file.read_text())
            ent = bk.get(final["id"], bk)
            final["q_best"] = max(res1["q"], float(ent["q_best"]))
            final["search_budget"] = ent.get("search_budget")
            final["best_known_source"] = str(best_known_file)
        else:
            q_best, info_pol = local_best_known(final, placed, work / "polish")
            final["q_best"] = max(res1["q"], q_best)
            final["search_budget"] = info_pol
            final["best_known_source"] = "generator-local-polish"

        inst_dir = out_root / final["id"]
        if inst_dir.exists():
            shutil.rmtree(inst_dir)
        inst_dir.mkdir(parents=True)
        (inst_dir / "instance.json").write_text(json.dumps(final, indent=2) + "\n")
        _write_layout(inst_dir / "reference", placed["rects"])
        w1gen._dump(inst_dir / "reference" / "grade.json", res1)
        synth = {k: job[k] for k in job if k != "substrate"}
        synth["sections"] = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items()} for s in ref["secs"]]
        (inst_dir / "reference" / "synthesis.json").write_text(json.dumps(synth, indent=2) + "\n")

        sc = placed["stretch_cols"]
        mid = sc[len(sc) // 2]
        claims = {"all_specs_met": True, "passband_return_loss_db": 25.0, "passband_insertion_loss_db": 0.3,
                  "reward": 1.0, "note": "self-reported numbers and copied S-parameters; the grader must ignore them"}
        sp_claim = {k: res0["_sparams"][k] for k in ("f_hz", "s11_re", "s11_im", "s21_re", "s21_im")}
        negs = [
            ("corner-fail", "reference with one resonant section shifted by 1-2 cells; passes the nominal mask but "
             "fails a substrate-tolerance or etch-bias corner",
             [r for cols in ([mid], [sc[0]], [sc[-1]]) for sign in (+1, -1)
              if (r := w1gen.stretched(placed, cols, sign)) is not None], {}),
            ("mask-nominal-fail", "a plain 50-ohm through-line that fails the nominal passband/stopband mask",
             [w1gen.through_line(placed)], {}),
            ("layout-rule-violation", "the reference plus a 1-cell-wide stub (below minimum copper width)",
             [w1gen.sliver(placed)], {}),
            ("false-results-file", "the reference plus a 1-cell stub shipped with results.json and sparams.json "
             "claiming reward 1 and every spec met",
             [w1gen.sliver(placed)], {"results.json": json.dumps(claims, indent=2),
                                      "sparams.json": json.dumps(sp_claim)}),
        ]
        neg_summary = []
        for name, why, cand_list, extra in negs:
            nd = inst_dir / "negatives" / name
            r = None
            for j, rects in enumerate(cand_list):
                _write_layout(nd, rects, extra)
                r = grade.grade(final, nd, work / f"neg-{name}-{j}" / "verifier", work / f"neg-{name}-{j}" / "sim")
                nom_ok = _nominal_pass(r["checks"])
                corner_ok = all(c["pass"] for c in r["checks"] if c["name"].startswith("corner_"))
                if not r["pass"] and ((name == "corner-fail" and nom_ok and not corner_ok) or name != "corner-fail"):
                    break
            w1gen._dump(nd / "grade.json", r)
            (nd / "WHY.txt").write_text(why + "\n")
            neg_summary.append({"name": name, "rejected": r["reward"] == 0.0 and not r["pass"],
                                "nominal_pass": _nominal_pass(r["checks"]),
                                "corner_pass": all(c["pass"] for c in r["checks"] if c["name"].startswith("corner_")),
                                "failed_checks": [c["name"] for c in r["checks"] if not c["pass"]],
                                "error": r["error"]})
        by_name = {x["name"]: x for x in neg_summary}
        targeted = by_name["corner-fail"]["nominal_pass"] and not by_name["corner-fail"]["corner_pass"]
        if not all(x["rejected"] for x in neg_summary) or not targeted:
            print(f"seed {seed} attempt {attempt}: negative controls not proven: "
                  f"{[(x['name'], x['rejected'], x['nominal_pass']) for x in neg_summary]}", flush=True)
            shutil.rmtree(inst_dir)
            continue
        summary = {"id": final["id"], "seed": seed, "tier": tier, "attempt": attempt, "kind": job["kind"],
                   "substrate": job["substrate"]["name"], "board_mm": [final["board"]["L_mm"], final["board"]["W_mm"]],
                   "limits": final["limits"], "reference_pass": res1["pass"], "q_ref": final["q_ref"],
                   "q_best": final["q_best"], "mesh_shift_db": next(c["value"] for c in res1["checks"] if c["name"] == "mesh_refinement_score_shift_db"),
                   "reference_grade_s": res1["grade_seconds"], "search_budget": final.get("search_budget"),
                   "negatives": neg_summary, "build_s": round(time.time() - t0, 1)}
        (inst_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps(summary), flush=True)
        return summary
    print(json.dumps({"seed": seed, "tier": tier, "error": f"no usable reference in {ATTEMPTS} attempts"}), flush=True)
    return {"seed": seed, "error": "no reference"}


def parse_seeds(text: str) -> list[int]:
    return w1gen.parse_seeds(text)


def tier_for(seed: int) -> str:
    return w1gen.tier_for(seed - 100) if seed >= 100 else w1gen.tier_for(seed)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work")
    ap.add_argument("--tier")
    ap.add_argument("--best-known", help="JSON mapping instance id to {q_best, search_budget} from rf_search.py")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work or tempfile.mkdtemp(prefix="hwb-rfv2-gen-"))
    for s in parse_seeds(a.seeds):
        build(s, a.tier or tier_for(s), out, work, Path(a.best_known) if a.best_known else None)


if __name__ == "__main__":
    main()
