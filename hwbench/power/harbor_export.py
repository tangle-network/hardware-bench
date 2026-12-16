"""Export generated DC-DC instances (generate.py output) as Harbor tasks.

usage: python3 -m hwbench.power.harbor_export --built build/dcdc --out harbor/dcdc --image ghcr.io/...@sha256:...
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import harbor
from . import instruction, netlist

AGENT_TIMEOUT_S = 3600
VERIFIER_TIMEOUT_S = 900


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--built", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--image", required=True)
    a = ap.parse_args()
    n = 0
    for inst_dir in sorted(Path(a.built).glob("dcdc-*")):
        inst = json.loads((inst_dir / "instance.json").read_text())
        if not (inst_dir / "summary.json").is_file():
            print(f"skip {inst_dir.name}: generation did not finish (no summary.json)")
            continue
        summary = json.loads((inst_dir / "summary.json").read_text())
        if not summary.get("reference_pass") or not all(x["rejected"] for x in summary["negatives"]):
            print(f"skip {inst['id']}: reference or a negative control did not prove out")
            continue
        harbor.export(Path(a.out) / inst["id"], family="dcdc", module="hwbench.power.grade", instance=inst,
                      instruction=instruction.render(inst),
                      app_files={"spec.json": json.dumps(inst, indent=2), "kit/controller.lib": netlist.controller_lib(inst)},
                      reference_dir=inst_dir / "reference", image=a.image,
                      agent_timeout=AGENT_TIMEOUT_S, verifier_timeout=VERIFIER_TIMEOUT_S)
        n += 1
    print(f"exported {n} dcdc tasks to {a.out}")


if __name__ == "__main__":
    main()
