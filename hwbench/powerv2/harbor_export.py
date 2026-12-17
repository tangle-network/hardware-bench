"""Export generated v2 power instances as Harbor tasks. Q_best, Q_ref, the Monte Carlo seed and the search budget
live only in tests/instance.json; /app/spec.json carries the public spec without them.

usage: python3 -m hwbench.powerv2.harbor_export --built build/powerv2 --out harbor/powerv2 --image ghcr.io/...@sha256:...
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import harbor
from ..power import netlist
from . import generate, instruction


def public_spec(inst: dict) -> dict:
    return {k: v for k, v in inst.items() if k not in generate.HIDDEN_KEYS}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--built", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--image", required=True)
    a = ap.parse_args()
    n = 0
    for inst_dir in sorted(Path(a.built).glob("powerv2-*")):
        inst = json.loads((inst_dir / "instance.json").read_text())
        if not (inst_dir / "summary.json").is_file():
            print(f"skip {inst_dir.name}: generation did not finish (no summary.json)")
            continue
        summary = json.loads((inst_dir / "summary.json").read_text())
        if not summary.get("reference_pass") or not all(x["rejected"] for x in summary["negatives"]):
            print(f"skip {inst['id']}: reference or a negative control did not prove out")
            continue
        harbor.export(Path(a.out) / inst["id"], family="powerv2", module="hwbench.powerv2.grade", instance=inst,
                      instruction=instruction.render(inst),
                      app_files={"spec.json": json.dumps(public_spec(inst), indent=2),
                                 "kit/controller.lib": netlist.controller_lib(inst)},
                      reference_dir=inst_dir / "reference", image=a.image,
                      agent_timeout=3600, verifier_timeout=1200, extra_packages=("power",))
        n += 1
    print(f"exported {n} powerv2 tasks to {a.out}")


if __name__ == "__main__":
    main()
