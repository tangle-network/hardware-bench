"""Export generated RF instances (generate.py output) as Harbor tasks.

usage: python3 -m hwbench.rf.harbor_export --built build/rf --out harbor/rf --image ghcr.io/...@sha256:...
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import harbor
from . import instruction

AGENT_TIMEOUT_S = 5400
VERIFIER_TIMEOUT_S = 900


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--built", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--image", required=True)
    a = ap.parse_args()
    kit = (Path(__file__).resolve().parent / "sim.py").read_text()
    n = 0
    for inst_dir in sorted(Path(a.built).glob("rf-*")):
        inst = json.loads((inst_dir / "instance.json").read_text())
        summary = json.loads((inst_dir / "summary.json").read_text())
        if not summary.get("reference_pass") or not all(x["rejected"] for x in summary["negatives"]):
            print(f"skip {inst['id']}: reference or a negative control did not prove out")
            continue
        harbor.export(Path(a.out) / inst["id"], family="rf", module="hwbench.rf.grade", instance=inst,
                      instruction=instruction.render(inst),
                      app_files={"spec.json": json.dumps(inst, indent=2), "kit/rfsim.py": kit},
                      reference_dir=inst_dir / "reference", image=a.image,
                      agent_timeout=AGENT_TIMEOUT_S, verifier_timeout=VERIFIER_TIMEOUT_S)
        n += 1
    print(f"exported {n} rf tasks to {a.out}")


if __name__ == "__main__":
    main()
