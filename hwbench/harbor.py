"""Writes one generated instance as a Harbor task directory.

Layout (https://harborframework.com):
  task.toml                 timeouts, resources, the pinned toolchain digest ([metadata]; the Dockerfile builds FROM it)
  instruction.md            the public task statement
  environment/Dockerfile    FROM the toolchain digest; copies only the public files to /app
  environment/app/...       spec.json and kit files the agent may read
  tests/test.sh             runs the family grader on /app/design, writes /logs/verifier/reward.txt
  tests/hwbench/...         the grader package (enters the box only at verification)
  tests/instance.json       the instance the grader checks against
  solution/solve.sh         copies the reference design into /app/design (proves solvability)

The grader package and instance live under tests/, which Harbor copies in only after the agent stops,
so the agent never sees the grader's code.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

PKG = Path(__file__).resolve().parent

TOML = """version = "1.0"

[metadata]
family = "{family}"
instance = "{iid}"
tier = "{tier}"
seed = {seed}
toolchain_image = "{image}"
score = "worst normalized margin to spec, clipped to [-1, 1]; >= 0 on every check means pass"
score_min = -1.0
score_max = 1.0
agent_may_run_solvers = true

[agent]
timeout_sec = {agent_timeout}

[verifier]
timeout_sec = {verifier_timeout}

[environment]
build_timeout_sec = 600
cpus = {cpus}
memory_mb = {memory_mb}
storage_mb = 10240
"""

TEST_SH = """#!/usr/bin/env bash
# Grade /app/design with the {family} grader. A grader fault exits non-zero without a reward (infra error);
# a bad or failing design writes reward 0.
set -uo pipefail
mkdir -p /logs/verifier
cd /tests
# The image's solvers, not the box's: a Tangle Sandbox box puts /nix/profile first and installs other versions on first use.
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin${{PATH:+:$PATH}}"
export PYTHONPATH=/tests HWBENCH_THREADS="${{HWBENCH_THREADS:-$(nproc)}}"
exec python3 -m {module} --instance /tests/instance.json --design /app/design --out /logs/verifier
"""

SOLVE_SH = """#!/usr/bin/env bash
# Reference solution: the generator's own design, which the grader passes.
set -euo pipefail
mkdir -p /app/design
cp -r "$(dirname "$0")/design/." /app/design/
"""


def export(task_dir: Path, *, family: str, module: str, instance: dict, instruction: str,
           app_files: dict[str, str], reference_dir: Path, image: str,
           agent_timeout: int, verifier_timeout: int, cpus: int = 12, memory_mb: int = 32768,
           extra_packages: tuple[str, ...] = ()) -> Path:
    task_dir = Path(task_dir)
    if task_dir.exists():
        shutil.rmtree(task_dir)
    env = task_dir / "environment"
    (env / "app").mkdir(parents=True)
    for rel, text in app_files.items():
        p = env / "app" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    (env / "Dockerfile").write_text(
        f"FROM {image}\nCOPY app/ /app/\nRUN mkdir -p /app/design\nWORKDIR /app\n")
    (task_dir / "instruction.md").write_text(instruction)
    (task_dir / "task.toml").write_text(TOML.format(
        family=family, iid=instance["id"], tier=instance.get("tier", ""), seed=instance.get("seed", 0),
        image=image, agent_timeout=agent_timeout, verifier_timeout=verifier_timeout, cpus=cpus, memory_mb=memory_mb))
    tests = task_dir / "tests"
    tests.mkdir()
    (tests / "instance.json").write_text(json.dumps(instance, indent=2))
    (tests / "test.sh").write_text(TEST_SH.format(family=family, module=module))
    (tests / "test.sh").chmod(0o755)
    fam = module.split(".")[1]
    dst = tests / "hwbench"
    dst.mkdir()
    for f in ("__init__.py", "common.py"):
        shutil.copy2(PKG / f, dst / f)
    shutil.copytree(PKG / fam, dst / fam, ignore=shutil.ignore_patterns("__pycache__", "generate.py", "reference.py", "harbor_export.py"))
    for extra in extra_packages:
        if extra != fam:
            shutil.copytree(PKG / extra, dst / extra, ignore=shutil.ignore_patterns("__pycache__", "generate.py", "harbor_export.py"))
    sol = task_dir / "solution"
    shutil.copytree(reference_dir, sol / "design", ignore=shutil.ignore_patterns("grade.json"))
    (sol / "solve.sh").write_text(SOLVE_SH)
    (sol / "solve.sh").chmod(0o755)
    return task_dir
