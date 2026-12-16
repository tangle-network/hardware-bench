"""Board copper and thermal model for the chained converter job: a 3D FR4 slab meshed by gmsh and solved
in Elmer (steady heat).

Model (stated verbatim in the task statement):
- Board W x H x 1.6 mm. Homogenized conductivity: in-plane k_xy = (k_cu * sum(t_cu) + k_fr4 * (1.6 mm - sum(t_cu))) / 1.6 mm,
  through-plane k_z = k_fr4. Under each FET pad the column through the board has
  k_z = k_fr4 + n_via * k_cu * A_via / A_pad (plated thermal vias, 0.3 mm drill, 25 um plating).
- Each part is a square pad of its footprint area centred at its (x, y), injecting its heat as a uniform flux.
- Every other top and bottom face convects to ambient with h_top / h_bottom; the board edges are adiabatic.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

from ..common import SolverError, run

K_CU = 385.0
K_FR4 = 0.30
T_BOARD_MM = 1.6
OZ_MM = 0.035  # 1 oz copper thickness
VIA_DRILL_MM = 0.3
VIA_PLATE_MM = 0.025
A_VIA_MM2 = math.pi * ((VIA_DRILL_MM / 2) ** 2 - (VIA_DRILL_MM / 2 - VIA_PLATE_MM) ** 2)


def conductivities(copper_oz: list[float]) -> tuple[float, float]:
    t_cu = sum(copper_oz) * OZ_MM
    k_xy = (K_CU * t_cu + K_FR4 * (T_BOARD_MM - t_cu)) / T_BOARD_MM
    return k_xy, K_FR4


def via_kz(n_via: int, pad_mm2: float) -> float:
    return K_FR4 + n_via * K_CU * A_VIA_MM2 / pad_mm2


def _mesh(work: Path, W: float, H: float, pads: dict[str, tuple[float, float, float]], size: float) -> dict:
    """pads: name -> (cx, cy, side). Returns {"bodies": {name: body_id}, "top": {name: bnd_id}, "conv": [bnd ids]}."""
    import gmsh
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("board")
        occ = gmsh.model.occ
        board = occ.addBox(0, 0, 0, W, H, T_BOARD_MM)
        cols = {n: occ.addBox(cx - s / 2, cy - s / 2, 0, s, s, T_BOARD_MM) for n, (cx, cy, s) in pads.items()}
        occ.fragment([(3, board)], [(3, t) for t in cols.values()])
        occ.synchronize()
        vols = [t for d, t in gmsh.model.getEntities(3)]
        body_of = {}
        for v in vols:
            x0, y0, _, x1, y1, _ = gmsh.model.getBoundingBox(3, v)
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            name = next((n for n, (px, py, s) in pads.items()
                         if abs(cx - px) < 1e-3 and abs(cy - py) < 1e-3 and abs((x1 - x0) - s) < 1e-3), "board")
            body_of.setdefault(name, []).append(v)
        bodies, tops, conv = {}, {}, []
        for i, (name, vs) in enumerate(sorted(body_of.items()), start=1):
            gmsh.model.addPhysicalGroup(3, vs, i)
            bodies[name] = i
        bid = 100
        for d, s in gmsh.model.getEntities(2):
            x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(2, s)
            if abs(z1 - z0) > 1e-6:
                continue  # edge faces: adiabatic
            on_top = abs(z0 - T_BOARD_MM) < 1e-6
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            name = next((n for n, (px, py, sd) in pads.items()
                         if on_top and abs(cx - px) < 1e-3 and abs(cy - py) < 1e-3 and abs((x1 - x0) - sd) < 1e-3), None)
            bid += 1
            gmsh.model.addPhysicalGroup(2, [s], bid)
            if name:
                tops[name] = bid
            else:
                conv.append((bid, "top" if on_top else "bottom"))
        gmsh.option.setNumber("Mesh.MeshSizeMax", size)
        gmsh.option.setNumber("Mesh.MeshSizeMin", size / 4)
        gmsh.model.mesh.generate(3)
        gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
        gmsh.write(str(work / "board.msh"))
    finally:
        gmsh.finalize()
    return {"bodies": bodies, "top": tops, "conv": conv}


def solve(work: Path, *, W: float, H: float, copper_oz: list[float], parts: dict, h_top: float, h_bottom: float,
          ta: float, mesh_mm: float = 2.0, timeout: float = 300) -> dict:
    """parts: name -> {"x", "y", "side" (mm), "power" (W), "vias" (int, optional)}. Returns per-part max pad temperature
    and the board maximum, in C."""
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    pads = {n: (p["x"], p["y"], p["side"]) for n, p in parts.items()}
    groups = _mesh(work, W, H, pads, mesh_mm)
    proc = run(["ElmerGrid", "14", "2", "board.msh", "-autoclean", "-out", "mesh"], work, 120, work / "elmergrid.log")
    if proc.returncode != 0:
        raise SolverError("ElmerGrid failed")
    k_xy, k_z = conductivities(copper_oz)
    mats, bodies = [], []
    for name, bid in sorted(groups["bodies"].items(), key=lambda kv: kv[1]):
        kz = k_z
        if name != "board" and parts[name].get("vias"):
            kz = via_kz(int(parts[name]["vias"]), parts[name]["side"] ** 2)
        mats.append(f"Material {bid}\n  Density = 1850\n  Heat Capacity = 1100\n"
                    f"  Heat Conductivity(3,3) = {k_xy:.6g} 0 0 0 {k_xy:.6g} 0 0 0 {kz:.6g}\nEnd")
        bodies.append(f"Body {bid}\n  Equation = 1\n  Material = {bid}\nEnd")
    bcs, i = [], 0
    for name, bnd in groups["top"].items():
        i += 1
        flux = parts[name]["power"] / (parts[name]["side"] * 1e-3) ** 2
        bcs.append(f"Boundary Condition {i}\n  Target Boundaries(1) = {bnd}\n  Heat Flux = {flux:.6g}\nEnd")
    for bnd, side in groups["conv"]:
        i += 1
        h = h_top if side == "top" else h_bottom
        bcs.append(f"Boundary Condition {i}\n  Target Boundaries(1) = {bnd}\n  Heat Transfer Coefficient = {h:.6g}\n"
                   f"  External Temperature = {ta + 273.15:.6g}\nEnd")
    sif = f"""Header
  Mesh DB "." "mesh"
End
Simulation
  Coordinate System = Cartesian 3D
  Coordinate Scaling = 0.001
  Simulation Type = Steady state
  Steady State Max Iterations = 1
End
Constants
  Stefan Boltzmann = 5.67e-8
End
{chr(10).join(bodies)}
{chr(10).join(mats)}
Equation 1
  Active Solvers(2) = 1 2
End
Solver 1
  Equation = Heat Equation
  Procedure = "HeatSolve" "HeatSolver"
  Variable = Temperature
  Linear System Solver = Iterative
  Linear System Iterative Method = BiCGStab
  Linear System Preconditioning = ILU0
  Linear System Max Iterations = 2000
  Linear System Convergence Tolerance = 1e-10
End
Solver 2
  Exec Solver = After Simulation
  Equation = ResultOutput
  Procedure = "ResultOutputSolve" "ResultOutputSolver"
  Output File Name = board
  Vtu Format = True
  Ascii Output = True
End
{chr(10).join(bcs)}
"""
    (work / "case.sif").write_text(sif)
    (work / "ELMERSOLVER_STARTINFO").write_text("case.sif\n")
    proc = run(["ElmerSolver", "case.sif"], work, timeout, work / "elmer.log")
    vtus = sorted((work / "mesh").glob("board*.vtu"))
    if proc.returncode != 0 or not vtus:
        raise SolverError("ElmerSolver did not produce a result")
    pts, temp = _read_vtu(vtus[-1])
    for v in vtus:
        v.unlink(missing_ok=True)  # ascii field files are large and read once
    out = {"board_max": float(temp.max() - 273.15), "parts": {}, "k_xy": k_xy}
    top = np.abs(pts[:, 2] - T_BOARD_MM) < 1e-6
    for n, (cx, cy, s) in pads.items():
        sel = top & (np.abs(pts[:, 0] - cx) <= s / 2 + 1e-6) & (np.abs(pts[:, 1] - cy) <= s / 2 + 1e-6)
        if not sel.any():
            raise SolverError(f"no mesh nodes on pad {n}")
        out["parts"][n] = float(temp[sel].max() - 273.15)
    return out


def _read_vtu(path: Path) -> tuple[np.ndarray, np.ndarray]:
    text = path.read_text()

    def block(pattern):
        m = re.search(pattern + r"[^>]*>(.*?)</DataArray>", text, re.S)
        if not m:
            raise SolverError(f"VTU field missing: {pattern}")
        return np.array(m.group(1).split(), dtype=float)

    pts = block(r'<Points>\s*<DataArray').reshape(-1, 3)
    temp = block(r'<DataArray[^>]*Name="temperature"')
    if pts.shape[0] != temp.shape[0]:
        raise SolverError("VTU point and temperature counts differ")
    return pts * (1.0 if pts[:, 2].max() > 0.01 else 1000.0), temp
