#!/usr/bin/env python3
"""RF family dev measurements on a gate host, inside the toolchain image.

usage: python3 tools/rf_dev.py --seeds 1,3 --out proof-out/dev [--determinism] [--refine]
  - builds each seed with the real generator (reference, limits, negatives)
  - --determinism: grades the reference twice more from scratch and compares S-parameters and verdicts
  - --refine: simulates the reference on a mesh refined 2x in x, y and z and grades it against the same limits
"""
import argparse
import copy
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hwbench.rf import generate, grade  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--determinism", action="store_true")
    ap.add_argument("--refine", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path("/tmp/rf-dev")
    for seed in generate.parse_seeds(a.seeds):
        t0 = time.time()
        summ = generate.build(seed, generate.tier_for(seed), out, work)
        print(f"[dev] seed {seed} built in {time.time() - t0:.0f}s", flush=True)
        if "error" in summ:
            continue
        inst_dir = out / summ["id"]
        inst = json.loads((inst_dir / "instance.json").read_text())
        ref = inst_dir / "reference"
        base = json.loads((ref / "grade.json").read_text())
        rec = {"id": summ["id"], "gen_worst_margin": base["worst_margin"]}
        if a.determinism:
            runs = []
            for k in range(2):
                r = grade.grade(inst, ref, work / f"det{seed}-{k}" / "v", work / f"det{seed}-{k}" / "w")
                runs.append(r)
                print(f"[dev] determinism {summ['id']} run {k}: pass={r['pass']} worst={r['worst_margin']} "
                      f"grade_s={r['grade_seconds']} sim={r['_sparams']['stats']}", flush=True)
            d = max(float(np.max(np.abs(np.array(runs[0]['_sparams'][key]) - np.array(runs[1]['_sparams'][key]))))
                    for key in ("s11_re", "s11_im", "s21_re", "s21_im"))
            rec["determinism"] = {"verdicts": [r["pass"] for r in runs], "worst": [r["worst_margin"] for r in runs],
                                  "max_abs_sparam_diff": d}
        if a.refine:
            fine = copy.deepcopy(inst)
            fine["rules"]["grid_mm"] = inst["rules"]["grid_mm"] / 2
            fine["sim"]["sub_cells"] = inst["sim"]["sub_cells"] * 2
            fine["sim"]["threads"] = os.cpu_count() or 4
            r = grade.grade(fine, ref, work / f"fine{seed}" / "v", work / f"fine{seed}" / "w")
            print(f"[dev] refine {summ['id']}: pass={r['pass']} worst={r['worst_margin']} error={r['error']} "
                  f"sim={r['_sparams']['stats'] if '_sparams' in r else None}", flush=True)
            rec["refine_2x"] = {"pass": r["pass"], "worst_margin": r["worst_margin"], "error": r["error"],
                                "checks": [(c["name"], round(c["value"], 3), c["limit"]) for c in r["checks"]],
                                "f_peak_hz": r["measured"].get("f_s21_peak_hz") if r["measured"] else None,
                                "coarse_f_peak_hz": base["measured"].get("f_s21_peak_hz"),
                                "coarse_checks": [(c["name"], round(c["value"], 3), c["limit"]) for c in base["checks"]]}
        (inst_dir / "dev.json").write_text(json.dumps(rec, indent=2))
        print("[dev] " + json.dumps(rec), flush=True)


if __name__ == "__main__":
    main()
