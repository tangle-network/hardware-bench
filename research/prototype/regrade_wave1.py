#!/usr/bin/env python3
"""Re-grade the wave-1 agent DC-DC designs with this repo's grader and compare each, value for value, with the grade
the board recorded (grade.json -> report["./verifier/metrics.json"]). Proves the toolchain a run rebuilt is the one the
board graded with, and measures what one grade costs.

usage: python3 research/prototype/regrade_wave1.py --instances <dir of dcdc-NNN.json> --designs research/wave1-dcdc-designs
       --out <dir> [--jobs 2] [--log <file>]
Prints one line per attempt as it finishes; writes <out>/<task>__<setup>__r<rep>__<attempt>.json and <out>/summary.json.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tarfile
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SKIP = {"grade_seconds", "checkerSandboxId"}


def same(a, b, path="", out=None):
    """Exact equality of two grade results (numbers bit for bit); collects the paths that differ."""
    out = [] if out is None else out
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            out.append(f"{path}: keys {sorted(set(a) ^ set(b))}")
        for k in sorted(set(a) & set(b)):
            if k in SKIP and path == "":
                continue
            same(a[k], b[k], f"{path}.{k}" if path else k, out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} vs {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            same(x, y, f"{path}[{i}]", out)
    elif isinstance(a, float) and isinstance(b, float):
        if a.hex() != b.hex():
            out.append(f"{path}: {a!r} vs {b!r}")
    elif a != b or type(a) is not type(b):
        out.append(f"{path}: {a!r} vs {b!r}")
    return out


def one(job):
    key, inst_path, cand_path, rec_path, out_path = job
    from hwbench.power import grade
    inst = json.loads(Path(inst_path).read_text())
    recorded = json.loads(Path(rec_path).read_text())["report"]["./verifier/metrics.json"]
    tmp = Path(tempfile.mkdtemp(prefix="hwb-regrade-"))
    try:
        with tarfile.open(cand_path, mode="r:gz") as t:
            t.extractall(tmp, filter="data")
        ddir = tmp / "design" if (tmp / "design").is_dir() else tmp
        t0 = time.time()
        c0 = os.times()
        res = grade.grade(inst, ddir, tmp / "verifier", tmp / "sim")
        c1 = os.times()
        wall = time.time() - t0
        cpu = (c1.children_user - c0.children_user) + (c1.children_system - c0.children_system)
        diffs = same(recorded, res)
        rec = {"key": key, "recorded_pass": recorded["pass"], "pass": res["pass"], "identical": not diffs,
               "diffs": diffs[:20], "wall_s": round(wall, 2), "child_cpu_s": round(cpu, 2),
               "error": res["error"], "result": res}
        Path(out_path).write_text(json.dumps(rec, indent=1, default=float) + "\n")
        return key, recorded["pass"], res["pass"], not diffs, diffs[:3], wall, cpu, res["error"]
    except Exception as exc:  # report, do not lose the other attempts
        return key, None, None, False, [f"exception: {exc!r}"], 0.0, 0.0, f"exception: {exc!r}"
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instances", required=True)
    ap.add_argument("--designs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--log", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    jobs = []
    for att in sorted(Path(a.designs).glob("*__*__r*/*/")):
        task = att.parent.name.split("__")[0]
        ip = Path(a.instances) / f"{task}.json"
        if not ip.is_file():
            print(f"{att}: no instance {ip.name}", file=sys.stderr)
            continue
        key = f"{att.parent.name}__{att.name}"
        jobs.append((key, str(ip), str(att / "candidate"), str(att / "grade.json"), str(out / f"{key}.json")))
    print(f"regrading {len(jobs)} designs, {a.jobs} at a time", flush=True)
    rows = []
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        for r in ex.map(one, jobs):
            key, rp, p, ident, diffs, wall, cpu, err = r
            rows.append(r)
            line = (f"regrade {key} recorded={rp} here={p} identical={ident} wall={wall:.1f}s cpu={cpu:.1f}s"
                    + (f" diffs={diffs}" if diffs else "") + (f" error={err}" if err else ""))
            print(line, flush=True)
            with open(a.log, "a") as f:
                f.write(line + "\n")
    ok = [r for r in rows if r[1] is not None]
    summary = {
        "designs": len(rows), "graded": len(ok),
        "recorded_pass": sum(1 for r in ok if r[1]), "pass": sum(1 for r in ok if r[2]),
        "verdict_agrees": sum(1 for r in ok if r[1] == r[2]),
        "identical": sum(1 for r in ok if r[3]),
        "mean_wall_s": round(sum(r[5] for r in ok) / max(len(ok), 1), 2),
        "mean_child_cpu_s": round(sum(r[6] for r in ok) / max(len(ok), 1), 2),
        "max_child_cpu_s": round(max((r[6] for r in ok), default=0), 2),
        "total_wall_s": round(time.time() - t0, 1), "jobs": a.jobs,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print("regrade summary " + json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
