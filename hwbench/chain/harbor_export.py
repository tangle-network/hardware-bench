"""Export generated chained-job instances as Harbor tasks.

usage: python3 -m hwbench.chain.harbor_export --built build/chain --out harbor/chain --image ghcr.io/...@sha256:...
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from .. import harbor
from ..power import netlist
from . import instruction

AGENT_TIMEOUT_S = 5400
VERIFIER_TIMEOUT_S = 1200


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--built", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--image", required=True)
    a = ap.parse_args()
    n = 0
    for inst_dir in sorted(Path(a.built).glob("chain-*")):
        inst = json.loads((inst_dir / "instance.json").read_text())
        if not (inst_dir / "summary.json").is_file():
            print(f"skip {inst_dir.name}: generation did not finish (no summary.json)")
            continue
        summary = json.loads((inst_dir / "summary.json").read_text())
        if not summary.get("reference_pass") or not all(x["rejected"] for x in summary["negatives"]):
            print(f"skip {inst['id']}: reference or a negative control did not prove out")
            continue
        task = harbor.export(Path(a.out) / inst["id"], family="converter-board", module="hwbench.chain.grade", instance=inst,
                             instruction=instruction.render(inst),
                             app_files={"spec.json": json.dumps(inst, indent=2), "kit/controller.lib": netlist.controller_lib(inst)},
                             reference_dir=inst_dir / "reference", image=a.image,
                             agent_timeout=AGENT_TIMEOUT_S, verifier_timeout=VERIFIER_TIMEOUT_S)
        # the chained grader imports the DC-DC grader
        pkg = Path(__file__).resolve().parent.parent
        shutil.copytree(pkg / "power", task / "tests" / "hwbench" / "power",
                        ignore=shutil.ignore_patterns("__pycache__", "generate.py", "reference.py", "harbor_export.py"))
        n += 1
    print(f"exported {n} chain tasks to {a.out}")


if __name__ == "__main__":
    main()
