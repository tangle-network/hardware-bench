"""RF family grader. Reads only design/layout.json, checks the layout rules, rebuilds the openEMS model from the
instance (hwbench.rf.sim, the same file the agent gets as /app/kit/rfsim.py), simulates it, and checks the
S-parameter masks.

usage: python3 -m hwbench.rf.grade --instance instance.json --design /app/design --out /logs/verifier
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

import numpy as np

from ..common import DesignError, SolverError, verdict
from . import sim

FAMILY = "rf"
SIM_TIMEOUT_S = 780


def run_sim(instance: dict, design_dir: Path, work: Path) -> dict:
    """Simulate in a child process (openEMS writes to fd 1 and can abort); return the parsed sparams.json."""
    work.mkdir(parents=True, exist_ok=True)
    spec_path = work / "spec.json"
    spec_path.write_text(json.dumps(instance))
    out = work / "sim"
    cmd = [sys.executable, "-m", "hwbench.rf.sim", "--spec", str(spec_path), "--design", str(design_dir),
           "--out", str(out), "--threads", str(instance["sim"]["threads"])]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=SIM_TIMEOUT_S,
                              cwd=str(Path(__file__).resolve().parents[2]))
    except subprocess.TimeoutExpired as exc:
        raise SolverError(f"openEMS exceeded {SIM_TIMEOUT_S}s") from exc
    (work / "sim.log").write_text(f"$ {' '.join(cmd)}\n# exit {proc.returncode} in {time.time() - t0:.1f}s\n"
                                  f"{proc.stdout[-20000:]}\n--- stderr ---\n{proc.stderr[-20000:]}")
    if proc.returncode == 3:
        raise DesignError((out / "layout_error.txt").read_text().strip())
    if proc.returncode != 0 or not (out / "sparams.json").is_file():
        raise SolverError(f"simulation exited {proc.returncode}: {proc.stderr.strip()[-400:]}")
    res = json.loads((out / "sparams.json").read_text())
    m = re.search(r"Time for (\d+) iterations with ([\d.eE+-]+) cells : ([\d.eE+-]+) sec", proc.stdout)
    if m:
        res["stats"]["timesteps"] = int(m.group(1))
        res["stats"]["mcells_per_s"] = round(int(m.group(1)) * float(m.group(2)) / max(float(m.group(3)), 1e-9) / 1e6, 1)
    else:  # progress lines "Timestep: <n> of <max>" as a fallback for the step count
        steps = re.findall(r"Timestep:\s*(\d+)", proc.stdout)
        if steps:
            res["stats"]["timesteps"] = int(steps[-1])
            res["stats"]["timesteps_source"] = "progress line (lower bound)"
    res["stats"]["solver_tail"] = [ln for ln in proc.stdout.splitlines() if ln.strip()][-3:]
    return res


def _band(f, lo, hi):
    return (f >= lo - 1e-3) & (f <= hi + 1e-3)


def evaluate(instance: dict, sp: dict) -> tuple[list[dict], dict]:
    f = np.asarray(sp["f_hz"])
    s11 = sim.db(sp["s11_re"], sp["s11_im"])
    s21 = sim.db(sp["s21_re"], sp["s21_im"])
    power = (np.hypot(sp["s11_re"], sp["s11_im"]) ** 2 + np.hypot(sp["s21_re"], sp["s21_im"]) ** 2)
    lim = instance["limits"]
    checks = []
    pb = lim["passband"]
    m = _band(f, pb["f1_hz"], pb["f2_hz"])
    if not m.any():
        raise SolverError("no frequency sample inside the passband")
    checks.append({"name": "passband_return_loss_worst", "value": float(np.min(-s11[m])), "limit": pb["rl_min_db"],
                   "kind": "min", "unit": "dB"})
    checks.append({"name": "passband_insertion_loss_worst", "value": float(np.max(-s21[m])), "limit": pb["il_max_db"],
                   "kind": "max", "unit": "dB"})
    for sb in lim["stopbands"]:
        m = _band(f, sb["f1_hz"], sb["f2_hz"])
        checks.append({"name": f"stopband_rejection_{sb['name']}", "value": float(np.min(-s21[m])),
                       "limit": sb["rej_min_db"], "kind": "min", "unit": "dB"})
    checks.append({"name": "passivity_max_s11sq_plus_s21sq", "value": float(np.max(power)),
                   "limit": lim["passivity_max"], "kind": "max", "unit": "ratio"})
    i = int(np.argmax(s21))
    step = max(1, len(f) // 200)
    measured = {
        "s21_peak_db": float(s21[i]), "f_s21_peak_hz": float(f[i]),
        "passivity_max": float(np.max(power)), "f_passivity_max_hz": float(f[int(np.argmax(power))]),
        "sim": sp.get("stats", {}),
        "curve": {"f_hz": f[::step].tolist(), "s11_db": np.round(s11[::step], 3).tolist(),
                  "s21_db": np.round(s21[::step], 3).tolist()},
    }
    return checks, measured


def grade(instance: dict, design_dir: Path, out_dir: Path, work: Path | None = None, sparams: dict | None = None) -> dict:
    """Grade one design. `sparams` lets the generator re-check limits on a simulation it already ran."""
    t0 = time.time()
    work = Path(work or tempfile.mkdtemp(prefix="hwb-rf-"))
    try:
        if sparams is None:
            sim.load_layout(instance, Path(design_dir))  # rule check first: a broken layout costs no simulation
            sparams = run_sim(instance, Path(design_dir), work)
        checks, measured = evaluate(instance, sparams)
        res = verdict(out_dir, FAMILY, checks, measured,
                      extra={"instance": instance["id"], "grade_seconds": round(time.time() - t0, 1)})
        res["_sparams"] = sparams
        return res
    except sim.LayoutError as exc:
        return verdict(out_dir, FAMILY, [], {}, error=f"design: {exc}",
                       extra={"instance": instance.get("id"), "grade_seconds": round(time.time() - t0, 1)})
    except (DesignError, SolverError) as exc:
        kind = "design" if isinstance(exc, DesignError) else "solver"
        return verdict(out_dir, FAMILY, [], {}, error=f"{kind}: {exc}",
                       extra={"instance": instance.get("id"), "grade_seconds": round(time.time() - t0, 1)})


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
    except Exception:  # an unexpected grader fault must not be mistaken for a design failure
        traceback.print_exc()
        raise SystemExit(2)


if __name__ == "__main__":
    main()
