"""The physics: mesh the card (hwbench.thermal.mesh in a bounded subprocess), convert it with ElmerGrid,
solve steady heat conduction in the card plane with ElmerSolver, and read the nodal temperatures back.

Plate model (stated in the instruction): the card is a thin plate; temperature is uniform through its
thickness, so in-plane conduction is 2D with sheet conductance G = sum(k_i t_i) of the layers present
(card laminate everywhere, plus the frame where the frame is). A component dissipates its power uniformly
over its footprint. Heat leaves only through the clamped edge segments: q' = h (T - T_wall) per metre of
edge. Every other edge and both faces are adiabatic.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from ..common import DesignError, SolverError, run

PKG_ROOT = Path(__file__).resolve().parents[2]
MESH_TIMEOUT_S = 300
ELMER_TIMEOUT_S = 300


def sheet_conductance(inst: dict) -> tuple[float, float]:
    """(card, frame) sheet conductances in W/K."""
    b, f = inst["board"], inst["frame"]
    return b["k_w_mk"] * b["t_mm"] * 1e-3, f["k_w_mk"] * f["t_mm"] * 1e-3


def frame_mass_g(inst: dict, area_mm2: float) -> float:
    f = inst["frame"]
    return area_mm2 * f["t_mm"] * f["density_g_cm3"] / 1000.0


def mesh(inst: dict, polys: list, work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    (work / "instance.json").write_text(json.dumps(inst))
    (work / "polygons.json").write_text(json.dumps(polys))
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PKG_ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    t0 = time.time()
    proc = run([sys.executable, "-m", "hwbench.thermal.mesh", "--instance", "instance.json", "--frame", "polygons.json",
                "--out", "."], cwd=work, timeout=MESH_TIMEOUT_S, log=work / "mesh.log", env=env)
    if proc.returncode == 3:
        raise DesignError("gmsh could not build or mesh the frame: " + json.loads((work / "mesh.json").read_text())["design_error"])
    if proc.returncode != 0:
        raise RuntimeError(f"mesh step exited {proc.returncode}: {proc.stderr[-2000:]}")
    info = json.loads((work / "mesh.json").read_text())
    info["mesh_s"] = round(time.time() - t0, 2)
    return info


def _names(path: Path) -> dict:
    """mesh.names from ElmerGrid: {'bodies': {name: idx}, 'boundaries': {name: idx}}."""
    out = {"bodies": {}, "boundaries": {}}
    if not path.is_file():
        return out
    sect = None
    for line in path.read_text().splitlines():
        low = line.lower()
        if line.startswith("!"):
            sect = "bodies" if "bod" in low else "boundaries" if "bound" in low else sect
            continue
        m = re.match(r"\s*\$\s*(\S+)\s*=\s*(\d+)", line)
        if m and sect:
            out[sect][m.group(1)] = int(m.group(2))
    return out


def _sif(inst: dict, info: dict, names: dict) -> str:
    gb, gf = sheet_conductance(inst)
    tw = inst["wall_temp_c"]
    parts = ["Header\n  CHECK KEYWORDS Warn\n  Mesh DB \".\" \"mesh\"\nEnd\n",
             "Simulation\n  Max Output Level = 3\n  Coordinate System = Cartesian 2D\n"
             "  Simulation Type = Steady state\n  Steady State Max Iterations = 1\n  Output Intervals = 1\nEnd\n",
             "Constants\n  Stefan Boltzmann = 5.670374419e-08\nEnd\n"]
    for i, b in enumerate(info["bodies"], start=1):
        idx = names["bodies"].get(b["name"], b["tag"])
        bf = f"  Body Force = {b['component'] + 1}\n" if b["component"] >= 0 else ""
        parts.append(f"Body {i}\n  Name = \"{b['name']}\"\n  Target Bodies(1) = {idx}\n  Equation = 1\n"
                     f"  Material = {2 if b['frame'] else 1}\n{bf}End\n")
    parts.append(f"Material 1\n  Name = \"card\"\n  Heat Conductivity = {gb:.10g}\n  Density = 1.0\nEnd\n")
    parts.append(f"Material 2\n  Name = \"card+frame\"\n  Heat Conductivity = {gb + gf:.10g}\n  Density = 1.0\nEnd\n")
    for j, c in enumerate(inst["components"]):
        area_m2 = (c["x1"] - c["x0"]) * (c["y1"] - c["y0"]) * 1e-6
        parts.append(f"Body Force {j + 1}\n  Name = \"{c['name']}\"\n  Heat Source = {c['power_w'] / area_m2:.10g}\nEnd\n")
    parts.append("Equation 1\n  Active Solvers(1) = 1\nEnd\n")
    parts.append("Solver 1\n  Equation = Heat Equation\n  Procedure = \"HeatSolve\" \"HeatSolver\"\n  Variable = Temperature\n"
                 "  Linear System Solver = Direct\n  Linear System Direct Method = UMFPack\n"
                 "  Nonlinear System Max Iterations = 1\n  Steady State Convergence Tolerance = 1.0e-8\nEnd\n")
    parts.append("Solver 2\n  Exec Solver = After Simulation\n  Equation = \"ResultOutput\"\n"
                 "  Procedure = \"ResultOutputSolve\" \"ResultOutputSolver\"\n  Output File Name = \"plate\"\n"
                 "  Output Format = String \"vtu\"\n  Binary Output = Logical False\n  Ascii Output = Logical True\n"
                 "  Single Precision = Logical False\n  Scalar Field 1 = Temperature\nEnd\n")
    for k, c in enumerate(inst["clamps"]):
        idx = names["boundaries"].get(f"clamp_{k}", k + 1)
        parts.append(f"Boundary Condition {k + 1}\n  Name = \"clamp_{k}\"\n  Target Boundaries(1) = {idx}\n"
                     f"  Heat Transfer Coefficient = {c['h_w_mk']:.10g}\n  External Temperature = {tw:.10g}\nEnd\n")
    return "\n".join(parts)


def _read_vtu(path: Path) -> tuple[np.ndarray, np.ndarray]:
    root = ET.parse(path).getroot()
    piece = next(root.iter("Piece"))
    pts_el = piece.find("Points").find("DataArray")
    t_el = None
    for da in piece.find("PointData").iter("DataArray"):
        if "temperature" in da.get("Name", "").lower():
            t_el = da
    if t_el is None:
        raise SolverError("Elmer output has no temperature field")
    for el in (pts_el, t_el):
        if el.get("format", "ascii") != "ascii":
            raise SolverError(f"Elmer wrote {el.get('format')} VTU data; ascii expected")
    pts = np.array(pts_el.text.split(), dtype=float).reshape(-1, 3)
    temp = np.array(t_el.text.split(), dtype=float)
    if temp.size != pts.shape[0] or not np.all(np.isfinite(temp)):
        raise SolverError("Elmer temperature field is incomplete or not finite")
    return pts, temp


def elmer(inst: dict, info: dict, work: Path) -> dict:
    t0 = time.time()
    p = run(["ElmerGrid", "14", "2", "mesh.msh", "-scale", "0.001", "0.001", "0.001", "-out", "mesh"],
            cwd=work, timeout=120, log=work / "elmergrid.log")
    if p.returncode != 0 or not (work / "mesh" / "mesh.nodes").is_file():
        raise SolverError(f"ElmerGrid failed (exit {p.returncode})")
    names = _names(work / "mesh" / "mesh.names")
    (work / "case.sif").write_text(_sif(inst, info, names))
    (work / "ELMERSOLVER_STARTINFO").write_text("case.sif\n")
    p = run(["ElmerSolver", "case.sif"], cwd=work, timeout=ELMER_TIMEOUT_S, log=work / "elmer.log")
    if p.returncode != 0 or "ALL DONE" not in p.stdout:
        raise SolverError(f"ElmerSolver did not finish (exit {p.returncode}); see elmer.log")
    vtus = sorted(work.rglob("plate*.vtu"))
    if not vtus:
        raise SolverError("ElmerSolver wrote no result file")
    pts, temp = _read_vtu(vtus[-1])
    # the ascii field, the gmsh mesh and the Elmer mesh are large and read once; keep only logs and the sif
    for v in vtus:
        v.unlink(missing_ok=True)
    (work / "mesh.msh").unlink(missing_ok=True)
    shutil.rmtree(work / "mesh", ignore_errors=True)
    xy = pts[:, :2] * 1000.0  # back to mm
    tw = inst["wall_temp_c"]
    comps = []
    for c in inst["components"]:
        tol = 1e-4
        sel = ((xy[:, 0] >= c["x0"] - tol) & (xy[:, 0] <= c["x1"] + tol)
               & (xy[:, 1] >= c["y0"] - tol) & (xy[:, 1] <= c["y1"] + tol))
        if not sel.any():
            raise SolverError(f"no mesh nodes inside component {c['name']}")
        comps.append({"name": c["name"], "t_max_c": float(temp[sel].max()), "t_mean_c": float(temp[sel].mean()),
                      "nodes": int(sel.sum())})
    return {"components": comps, "t_max_c": float(temp.max()), "t_min_c": float(temp.min()), "wall_temp_c": tw,
            "elmer_s": round(time.time() - t0, 2), "result_nodes": int(temp.size), "names": names}
