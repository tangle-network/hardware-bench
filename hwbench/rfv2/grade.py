"""v2 RF inverse-design grader. Reads only design/layout.json, checks the wave-1 layout rules, simulates nominal,
four substrate/etch corners and a 2x planar mesh refinement in openEMS, and scores feasible layouts by clipped gap
closed on worst-case mask margin (dB).

usage: python3 -m hwbench.rfv2.grade --instance instance.json --design /app/design --out /logs/verifier
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from ..common import DesignError, SolverError, env_threads
from ..rf import sim, grade as w1grade
from . import quality, robust

FAMILY = "rfv2"


def _round9(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    if isinstance(v, int) or not math.isfinite(v) or v == 0.0:
        return v if v != 0.0 else 0.0
    return float(f"{v:.9g}")


def _round_tree(obj):
    if isinstance(obj, dict):
        return {k: _round_tree(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round_tree(v) for v in obj]
    return _round9(obj)


def run_rects(spec: dict, rects: list, work: Path, tag: str) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    ddir = work / "design"
    ddir.mkdir(parents=True, exist_ok=True)
    g = spec["rules"]["grid_mm"]
    lay = {"units": "mm", "rects": [[round(v * g, 6) for v in r] for r in rects]}
    (ddir / "layout.json").write_text(json.dumps(lay))
    spath = work / "spec.json"
    spath.write_text(json.dumps(spec))
    out = work / "sim"
    cmd = [sys.executable, "-m", "hwbench.rf.sim", "--spec", str(spath), "--design", str(ddir),
           "--out", str(out), "--threads", str(spec["sim"]["threads"])]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=w1grade.SIM_TIMEOUT_S,
                              cwd=str(Path(__file__).resolve().parents[2]))
    except subprocess.TimeoutExpired as exc:
        raise SolverError(f"openEMS ({tag}) exceeded {w1grade.SIM_TIMEOUT_S}s") from exc
    (work / "sim.log").write_text(f"$ {' '.join(cmd)}\n# exit {proc.returncode} in {time.time() - t0:.1f}s\n"
                                  f"{proc.stdout[-20000:]}\n--- stderr ---\n{proc.stderr[-20000:]}")
    if proc.returncode == 3:
        raise DesignError((out / "layout_error.txt").read_text().strip())
    if proc.returncode != 0 or not (out / "sparams.json").is_file():
        raise SolverError(f"openEMS ({tag}) exited {proc.returncode}: {proc.stderr.strip()[-400:]}")
    res = json.loads((out / "sparams.json").read_text())
    m = re.search(r"Time for (\d+) iterations with ([\d.eE+-]+) cells : ([\d.eE+-]+) sec", proc.stdout)
    if m:
        res["stats"]["timesteps"] = int(m.group(1))
        res["stats"]["mcells_per_s"] = round(int(m.group(1)) * float(m.group(2)) / max(float(m.group(3)), 1e-9) / 1e6, 1)
    res["stats"]["wall_s_measured"] = round(time.time() - t0, 3)
    return res


def _mask_checks(spec: dict, sp: dict, prefix: str = "") -> list[dict]:
    lim = spec["limits"]
    f = np.asarray(sp["f_hz"])
    s11 = sim.db(sp["s11_re"], sp["s11_im"])
    s21 = sim.db(sp["s21_re"], sp["s21_im"])
    power = np.hypot(sp["s11_re"], sp["s11_im"]) ** 2 + np.hypot(sp["s21_re"], sp["s21_im"]) ** 2
    checks = []
    pb = lim["passband"]
    m = (f >= pb["f1_hz"] - 1e-3) & (f <= pb["f2_hz"] + 1e-3)
    checks.append({"name": f"{prefix}passband_insertion_loss_worst", "value": float(np.max(-s21[m])),
                   "limit": pb["il_max_db"], "kind": "max", "unit": "dB"})
    checks.append({"name": f"{prefix}passband_return_loss_worst", "value": float(np.min(-s11[m])),
                   "limit": pb["rl_min_db"], "kind": "min", "unit": "dB"})
    for sb in lim["stopbands"]:
        m = (f >= sb["f1_hz"] - 1e-3) & (f <= sb["f2_hz"] + 1e-3)
        checks.append({"name": f"{prefix}stopband_rejection_{sb['name']}", "value": float(np.min(-s21[m])),
                       "limit": sb["rej_min_db"], "kind": "min", "unit": "dB"})
    checks.append({"name": f"{prefix}passivity_max_s11sq_plus_s21sq", "value": float(np.max(power)),
                   "limit": lim["passivity_max"], "kind": "max", "unit": "ratio"})
    for c in checks:
        c["margin"] = round(w1grade.margin(c["value"], c["limit"], c["kind"]), 9)
        c["pass"] = c["margin"] >= 0
    return checks


def evaluate(spec: dict, lay: dict, design_dir: Path, work: Path, corners: bool = True, mesh: bool = True) -> tuple[list[dict], dict, dict]:
    rects = [tuple(r) for r in lay["rects"]]
    ras = lay["raster"]
    tasks = [("nominal", spec, rects)]
    if corners:
        for c in robust.corners(spec):
            try:
                cs, cr = robust.corner_spec_and_rects(spec, rects, ras, c)
                tasks.append((c["name"], cs, cr))
            except ValueError as exc:
                tasks.append((c["name"], None, str(exc)))
    if mesh:
        ms, mr = robust.refined_spec_and_rects(spec, rects, 2)
        tasks.append(("mesh_2x", ms, mr))

    def one(job):
        tag, sp_spec, r = job
        if sp_spec is None:
            return tag, None, r
        sp = run_rects(sp_spec, r, work / tag, tag)
        return tag, sp, None

    workers = max(1, min(len(tasks), env_threads() // max(1, int(spec["sim"]["threads"]))))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(one, tasks))

    nominal_sp = next(r[1] for r in results if r[0] == "nominal")
    checks = _mask_checks(spec, nominal_sp)
    q_nom = quality.quality(spec, nominal_sp)
    corner_q = {}
    for tag, sp, err in results[1:]:
        if tag == "mesh_2x":
            continue
        if sp is None:
            checks.append({"name": f"corner_{tag}/connected", "value": 0, "limit": 1, "kind": "min", "unit": "bool",
                           "margin": -1.0, "pass": False, "error": err})
            corner_q[tag] = None
        else:
            checks.extend(_mask_checks(spec, sp, prefix=f"corner_{tag}/"))
            corner_q[tag] = quality.quality(spec, sp)
    if mesh:
        mesh_sp = next(r[1] for r in results if r[0] == "mesh_2x")
        q_mesh = quality.quality(spec, mesh_sp)
        shift = abs(q_nom - q_mesh)
        checks.append({"name": "mesh_refinement_score_shift_db", "value": shift, "limit": spec["mesh_slack_db"],
                       "kind": "max", "unit": "dB"})
        checks[-1]["margin"] = round(w1grade.margin(shift, spec["mesh_slack_db"], "max"), 9)
        checks[-1]["pass"] = checks[-1]["margin"] >= 0
    else:
        mesh_sp, q_mesh = None, None

    measured = {
        "q_margin_db": q_nom, "corner_q_margin_db": corner_q, "q_mesh_2x_db": q_mesh,
        "sim": nominal_sp.get("stats", {}),
        "corners": {tag: {"sim": sp["stats"], "margins_db": dict(quality.band_margins(spec, sp))}
                    for tag, sp, _ in results[1:] if sp is not None and tag != "mesh_2x"},
    }
    return checks, measured, {"nominal_sp": nominal_sp, "mesh_sp": mesh_sp, "corner_sps": {t: s for t, s, _ in results[1:] if s is not None}}


def _verdict(out_dir: Path, spec: dict, checks: list[dict], measured: dict, error: str | None, t0: float) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    passed = error is None and bool(checks) and all(c["pass"] for c in checks)
    q = measured.get("q_margin_db") if error is None else None
    reward = quality.gap_closed(q, float(spec["q_ref"]), float(spec["q_best"])) if passed and q is not None else 0.0
    worst = min((c["margin"] for c in checks), default=-1.0) if error is None else -1.0
    result = _round_tree({
        "family": FAMILY,
        "pass": passed,
        "reward": round(reward, 9),
        "score": round(reward, 9),
        "worst_margin": worst,
        "q": q,
        "q_ref": spec.get("q_ref"),
        "q_best": spec.get("q_best"),
        "checkerSandboxId": os.environ.get("CHECKER_SANDBOX_ID"),
        "error": error,
        "checks": checks,
        "measured": measured,
        "instance": spec.get("id"),
        "grade_seconds": round(time.time() - t0, 2),
    })
    (out_dir / "metrics.json").write_text(json.dumps(result, indent=2, default=float) + "\n")
    (out_dir / "reward.txt").write_text(f"{result['reward']:.9f}\n")
    print(f"[hwbench] family={FAMILY} pass={passed} reward={result['reward']} q={q} worst_margin={worst} error={error}")
    for c in checks:
        if not c["pass"]:
            print(f"FAIL {c['name']}: {c['value']} ({c['kind']} {c['limit']} {c.get('unit', '')})")
    return result


def grade(instance: dict, design_dir: Path, out_dir: Path, work: Path | None = None) -> dict:
    t0 = time.time()
    work = Path(work or tempfile.mkdtemp(prefix="hwb-rfv2-"))
    try:
        lay = sim.load_layout(instance, Path(design_dir))
        checks, measured, _ = evaluate(instance, lay, Path(design_dir), work)
        return _verdict(out_dir, instance, checks, measured, None, t0)
    except sim.LayoutError as exc:
        return _verdict(out_dir, instance, [], {}, f"design: {exc}", t0)
    except (DesignError, SolverError) as exc:
        kind = "design" if isinstance(exc, DesignError) else "solver"
        return _verdict(out_dir, instance, [], {}, f"{kind}: {exc}", t0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance", required=True)
    ap.add_argument("--design", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work")
    a = ap.parse_args()
    inst = json.loads(Path(a.instance).read_text())
    try:
        grade(inst, Path(a.design), Path(a.out), Path(a.work) if a.work else None)
    except Exception:
        traceback.print_exc()
        raise SystemExit(2)


if __name__ == "__main__":
    main()
