"""Thermal family grader. Reads only design/frame.json that the agent produced, meshes the card with the
submitted heat frame (gmsh), solves steady conduction (Elmer), and checks every component's case temperature,
the frame mass budget and the keep-outs.

usage: python3 -m hwbench.thermal.grade --instance instance.json --design /app/design --out /logs/verifier
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
import traceback
from pathlib import Path

from ..common import DesignError, SolverError, verdict
from . import geometry, solve

FAMILY = "thermal"
KEEPOUT_TOL_MM2 = 0.01


def evaluate(inst: dict, polys: list, work: Path) -> tuple[list[dict], dict]:
    info = solve.mesh(inst, polys, work)
    res = solve.elmer(inst, info, work)
    tw = inst["wall_temp_c"]
    checks = []
    for c, r in zip(inst["components"], res["components"]):
        checks.append({"name": f"case_rise_{c['name']}", "value": r["t_max_c"] - tw,
                       "limit": c["t_case_max_c"] - tw, "kind": "max", "unit": "K above wall"})
    mass = solve.frame_mass_g(inst, info["frame_area_mm2"])
    checks.append({"name": "frame_mass", "value": mass, "limit": inst["frame_mass_max_g"], "kind": "max", "unit": "g"})
    checks.append({"name": "frame_area_in_keepouts", "value": info["keepout_overlap_mm2"], "limit": KEEPOUT_TOL_MM2,
                   "kind": "max", "unit": "mm^2"})
    measured = {
        "component_case_temp_c": {r["name"]: r["t_max_c"] for r in res["components"]},
        "component_mean_temp_c": {r["name"]: r["t_mean_c"] for r in res["components"]},
        "card_t_max_c": res["t_max_c"], "wall_temp_c": tw,
        "frame_area_mm2": info["frame_area_mm2"], "frame_mass_g": mass, "polygons": len(polys),
        "mesh": {"nodes": info["nodes"], "triangles": info["triangles"], "surfaces": info["surfaces"],
                 "clamp_length_mm": [c["length_mm"] for c in info["clamps"]], "mesh_s": info["mesh_s"]},
        "elmer_s": res["elmer_s"],
    }
    return checks, measured


def grade(instance: dict, design_dir: Path, out_dir: Path, work: Path | None = None) -> dict:
    t0 = time.time()
    work = Path(work or tempfile.mkdtemp(prefix="hwb-thermal-"))
    try:
        f = Path(design_dir) / "frame.json"
        if not f.is_file():
            raise DesignError("missing design/frame.json")
        polys = geometry.load_polygons(f.read_text(), instance)
        checks, measured = evaluate(instance, polys, work)
        return verdict(out_dir, FAMILY, checks, measured,
                       extra={"instance": instance["id"], "grade_seconds": round(time.time() - t0, 1)})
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
