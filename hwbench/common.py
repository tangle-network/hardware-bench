"""Shared grader plumbing: SPICE number parsing, solver runs, verdict files."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import time
from pathlib import Path

SPICE_SUFFIX = {
    "t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "mil": 25.4e-6,
    "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15,
}
_NUM = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)(meg|mil|[tgkmunpf])?[a-z]*$", re.I)


def spice_number(text: str) -> float:
    """Parse a SPICE number such as 4.7u, 10k, 1meg, 2.2e-6."""
    m = _NUM.match(str(text).strip().lower())
    if not m:
        raise ValueError(f"not a SPICE number: {text!r}")
    value = float(m.group(1))
    if m.group(2):
        value *= SPICE_SUFFIX[m.group(2).lower()]
    if not math.isfinite(value):
        raise ValueError(f"not finite: {text!r}")
    return value


class DesignError(Exception):
    """The submission is malformed or breaks a rule; it fails, it is not an infrastructure error."""


class SolverError(Exception):
    """The solver could not run on a well-formed design (the run is graded as a fail with this reason)."""


def run(cmd: list[str], cwd: Path, timeout: float, log: Path | None = None,
        env: dict | None = None) -> subprocess.CompletedProcess:
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        raise SolverError(f"{cmd[0]} exceeded {timeout:.0f}s") from exc
    if log is not None:
        log.write_text(f"$ {' '.join(cmd)}\n# exit {proc.returncode} in {time.time() - t0:.1f}s\n"
                       f"{proc.stdout[-20000:]}\n--- stderr ---\n{proc.stderr[-20000:]}")
    return proc


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha256_tree(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def margin(value: float, limit: float, kind: str) -> float:
    """Signed normalized margin: >= 0 meets the limit. kind is 'min' (value >= limit) or 'max'."""
    scale = abs(limit) if abs(limit) > 1e-12 else 1.0
    return (value - limit) / scale if kind == "min" else (limit - value) / scale


def verdict(out_dir: Path, family: str, checks: list[dict], measured: dict, error: str | None = None,
            extra: dict | None = None) -> dict:
    """Write reward.txt (1 pass / 0 fail) and metrics.json. Every check is {name, value, limit, kind, unit}."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for c in checks:
        if c.get("value") is None or not math.isfinite(float(c["value"])):
            c["margin"] = -1.0
            c["pass"] = False
        else:
            c["margin"] = round(margin(float(c["value"]), float(c["limit"]), c["kind"]), 6)
            c["pass"] = c["margin"] >= 0
    passed = error is None and bool(checks) and all(c["pass"] for c in checks)
    worst = min((c["margin"] for c in checks), default=-1.0) if error is None else -1.0
    result = {
        "family": family,
        "pass": passed,
        "reward": 1 if passed else 0,
        # continuous secondary score: the worst normalized margin to spec, clipped to [-1, 1]
        "score": max(-1.0, min(1.0, worst)),
        "worst_margin": worst,
        "checkerSandboxId": os.environ.get("CHECKER_SANDBOX_ID"),
        "error": error,
        "checks": checks,
        "measured": measured,
        **(extra or {}),
    }
    (out_dir / "metrics.json").write_text(json.dumps(result, indent=2, default=float))
    (out_dir / "reward.txt").write_text("1\n" if passed else "0\n")
    lines = [f"{'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['value']} ({c['kind']} {c['limit']} {c.get('unit', '')})"
             for c in checks]
    print(f"[hwbench] family={family} pass={passed} worst_margin={worst} error={error}")
    print("\n".join(lines))
    return result


def env_threads() -> int:
    try:
        return max(1, int(os.environ.get("HWBENCH_THREADS", os.cpu_count() or 2)))
    except ValueError:
        return 2
