"""Builds the card geometry with gmsh (OpenCASCADE) and meshes it for Elmer.

Runs as its own process so the grader can bound its time:
  python3 -m hwbench.thermal.mesh --instance instance.json --frame polygons.json --out <dir>
Writes <dir>/mesh.msh (gmsh 2.2, physical groups named) and <dir>/mesh.json. Exit 0 on success,
3 when the geometry cannot be built from the submitted outline (a design failure, reason in mesh.json).

One boolean fragment of the card outline with every frame polygon, component footprint and keep-out makes
disjoint pieces; each piece is classified by which inputs it came from. So overlapping frame polygons count
once, and the frame area inside keep-outs is measured exactly.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

MAX_NODES = 400_000
TOL = 1e-6  # mm


def _poly(occ, pts):
    tags = [occ.addPoint(float(x), float(y), 0.0) for x, y in pts]
    lines = [occ.addLine(tags[i], tags[(i + 1) % len(tags)]) for i in range(len(tags))]
    return occ.addPlaneSurface([occ.addCurveLoop(lines)])


def _rect(occ, r):
    return occ.addRectangle(r["x0"], r["y0"], 0.0, r["x1"] - r["x0"], r["y1"] - r["y0"])


def build(inst: dict, polys: list, out: Path) -> dict:
    import gmsh

    W, H = float(inst["board"]["w_mm"]), float(inst["board"]["h_mm"])
    gmsh.initialize(readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.NumThreads", 1)
        gmsh.option.setNumber("Geometry.OCCParallel", 0)
        gmsh.model.add("card")
        occ = gmsh.model.occ
        # card outline, with each clamp's end points as vertices so clamp edges are whole curves
        xb = {0.0, W}
        xt = {0.0, W}
        for c in inst["clamps"]:
            (xb if c["edge"] == "bottom" else xt).update({float(c["x0"]), float(c["x1"])})
        outline = [(x, 0.0) for x in sorted(xb)] + [(x, H) for x in sorted(xt, reverse=True)]
        board = _poly(occ, outline)
        frame = [_poly(occ, p) for p in polys]
        comps = [_rect(occ, c) for c in inst["components"]]
        kos = [_rect(occ, k) for k in inst["keepouts"]]
        tools = [(2, t) for t in frame + comps + kos]
        if tools:
            _, omap = occ.fragment([(2, board)], tools)
        else:
            omap = [[(2, board)]]
        occ.synchronize()

        def pieces(i):
            return {t for d, t in omap[i] if d == 2}

        board_set = pieces(0)
        nf, nc = len(frame), len(comps)
        frame_set = set().union(*(pieces(1 + i) for i in range(nf))) if nf else set()
        comp_sets = [pieces(1 + nf + j) for j in range(nc)]
        ko_set = set().union(*(pieces(1 + nf + nc + k) for k in range(len(kos)))) if kos else set()
        surfaces = sorted(t for d, t in gmsh.model.getEntities(2))
        stray = [s for s in surfaces if s not in board_set]
        if stray:
            raise ValueError(f"{len(stray)} geometry pieces fall outside the card outline")

        def mass(ts):
            return sum(occ.getMass(2, t) for t in ts)

        frame_area = mass(frame_set)
        ko_overlap = mass(frame_set & ko_set)
        comp_area = [mass(s) for s in comp_sets]

        groups: dict[tuple, list] = {}
        for s in surfaces:
            j = next((j for j in range(nc) if s in comp_sets[j]), -1)
            groups.setdefault((int(s in frame_set), j), []).append(s)
        bodies = []
        for tag, (key, ss) in enumerate(sorted(groups.items()), start=1):
            f, j = key
            name = f"body_f{f}_c{j if j >= 0 else 'n'}"
            gmsh.model.addPhysicalGroup(2, ss, tag)
            gmsh.model.setPhysicalName(2, tag, name)
            bodies.append({"tag": tag, "name": name, "frame": bool(f), "component": j})

        ext = gmsh.model.getBoundary([(2, s) for s in surfaces], combined=True, oriented=False)
        clamp_curves = [[] for _ in inst["clamps"]]
        for d, ctag in ext:
            ctag = abs(ctag)
            x0, y0, _, x1, y1, _ = gmsh.model.getBoundingBox(1, ctag)
            edge = "bottom" if y1 < TOL else "top" if y0 > H - TOL else None
            if edge is None:
                continue
            for k, c in enumerate(inst["clamps"]):
                if c["edge"] == edge and x0 >= c["x0"] - TOL and x1 <= c["x1"] + TOL:
                    clamp_curves[k].append(ctag)
                    break
        clamps = []
        for k, cs in enumerate(clamp_curves):
            if not cs:
                raise RuntimeError(f"clamp {k} has no boundary curves")  # grader fault: the card outline carries them
            gmsh.model.addPhysicalGroup(1, cs, k + 1)
            gmsh.model.setPhysicalName(1, k + 1, f"clamp_{k}")
            clamps.append({"tag": k + 1, "name": f"clamp_{k}", "length_mm": sum(occ.getMass(1, t) for t in cs)})

        m = inst["mesh"]
        gmsh.option.setNumber("Mesh.MeshSizeMax", float(m["size_max_mm"]))
        gmsh.option.setNumber("Mesh.MeshSizeMin", 0.0)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)
        gmsh.option.setNumber("Mesh.Algorithm", int(m["algorithm"]))
        gmsh.option.setNumber("Mesh.ElementOrder", 1)
        gmsh.model.mesh.generate(2)
        nodes = int(gmsh.model.mesh.getNodes()[0].size)
        if nodes > MAX_NODES:
            raise ValueError(f"the outline needs {nodes} mesh nodes; at most {MAX_NODES} allowed (features too fine)")
        etypes, etags, _ = gmsh.model.mesh.getElements(2)
        elements = int(sum(len(t) for t in etags))
        gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
        gmsh.option.setNumber("Mesh.SaveAll", 0)
        gmsh.write(str(out / "mesh.msh"))
    finally:
        gmsh.finalize()
    return {"frame_area_mm2": frame_area, "keepout_overlap_mm2": ko_overlap, "component_area_mm2": comp_area,
            "bodies": bodies, "clamps": clamps, "nodes": nodes, "triangles": elements, "surfaces": len(surfaces)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance", required=True)
    ap.add_argument("--frame", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    inst = json.loads(Path(a.instance).read_text())
    polys = json.loads(Path(a.frame).read_text())
    try:
        info = build(inst, polys, out)
    except RuntimeError:
        raise
    except Exception as exc:  # OpenCASCADE or gmsh could not build or mesh this outline
        (out / "mesh.json").write_text(json.dumps({"design_error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(3)
    (out / "mesh.json").write_text(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
