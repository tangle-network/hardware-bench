"""Export generated v2 RF instances as Harbor tasks on the openEMS (b99fec95) toolchain image.
Q_best, search budget and search source live only in tests/instance.json.

usage: python3 -m hwbench.rfv2.harbor_export --built build/rfv2 --out harbor/rfv2 --image ghcr.io/...@sha256:...
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from .. import harbor
from . import instruction

RF_IMAGE = "ghcr.io/tangle-network/hardware-bench-toolchain@sha256:b99fec95fb251ad9218bec8c83d7b80b6bf19d0e9528066b5745dc7a7c594957"
HIDDEN_KEYS = ("q_best", "search_budget", "best_known_source")


def public_spec(inst: dict) -> dict:
    return {k: v for k, v in inst.items() if k not in HIDDEN_KEYS}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--built", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--image", default=RF_IMAGE)
    a = ap.parse_args()
    if not re.fullmatch(r"[a-z0-9./_-]+@sha256:[0-9a-f]{64}", a.image):
        raise SystemExit("--image must be repository@sha256:<64 hex>")
    kit = (Path(__file__).resolve().parents[1] / "rf" / "sim.py").read_text()
    n = 0
    for inst_dir in sorted(Path(a.built).glob("rfv2-*")):
        inst = json.loads((inst_dir / "instance.json").read_text())
        if not (inst_dir / "summary.json").is_file():
            print(f"skip {inst_dir.name}: generation did not finish (no summary.json)")
            continue
        summary = json.loads((inst_dir / "summary.json").read_text())
        if not summary.get("reference_pass") or not all(x["rejected"] for x in summary["negatives"]):
            print(f"skip {inst['id']}: reference or a negative control did not prove out")
            continue
        harbor.export(Path(a.out) / inst["id"], family="rfv2", module="hwbench.rfv2.grade", instance=inst,
                      instruction=instruction.render(inst),
                      app_files={"spec.json": json.dumps(public_spec(inst), indent=2), "kit/rfsim.py": kit},
                      reference_dir=inst_dir / "reference", image=a.image,
                      agent_timeout=7200, verifier_timeout=1800, extra_packages=("rf",))
        n += 1
    print(f"exported {n} rfv2 tasks to {a.out}")


if __name__ == "__main__":
    main()
