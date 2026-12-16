"""Renders the public task statement for a thermal instance. Every model, boundary condition, mesh setting
and limit the grader applies is stated, so an engineer can verify a design with gmsh and Elmer before submitting."""
from __future__ import annotations

from .geometry import MAX_POLYGONS, MAX_VERTS_PER_POLYGON, MAX_VERTS_TOTAL, MIN_AREA_MM2, MIN_EDGE_MM
from .grade import KEEPOUT_TOL_MM2
from .mesh import MAX_NODES


def render(inst: dict) -> str:
    b, f = inst["board"], inst["frame"]
    W, H = b["w_mm"], b["h_mm"]
    gb = b["k_w_mk"] * b["t_mm"] * 1e-3
    gf = f["k_w_mk"] * f["t_mm"] * 1e-3
    tw = inst["wall_temp_c"]
    comp_rows = "\n".join(
        f"| `{c['name']}` | [{c['x0']:g}, {c['x1']:g}] x [{c['y0']:g}, {c['y1']:g}] | {c['power_w']:g} | {c['t_case_max_c']:g} |"
        for c in inst["components"])
    ko_rows = "\n".join(f"| `{k['name']}` | [{k['x0']:g}, {k['x1']:g}] x [{k['y0']:g}, {k['y1']:g}] |" for k in inst["keepouts"])
    cl_rows = "\n".join(
        f"| {c['edge']} edge (y = {0 if c['edge'] == 'bottom' else H:g} mm) | x in [{c['x0']:g}, {c['x1']:g}] | {c['h_w_mk']:g} |"
        for c in inst["clamps"])
    total = sum(c["power_w"] for c in inst["components"])
    return f"""# Lay out the heat frame of a {W:g} x {H:g} mm conduction-cooled card

You are the thermal engineer on a conduction-cooled plug-in card. There is no airflow: every watt the parts
dissipate must travel through the card and a machined {f['material']} heat frame bonded to it, out to the
wedge-lock clamps on the card edges, which press the card against a chassis cold wall. The parts, their powers
and their positions are fixed. You decide where the frame goes. Frame stock is fixed at {f['t_mm']:g} mm thick and
the frame has a mass budget, so you cannot cover the whole card. A design passes only if **every** limit below
holds in the grader's own finite-element solution.

Task id `{inst['id']}`, difficulty tier `{inst['tier']}`.

## What to deliver

Write `/app/design/frame.json`: the frame outline as one or more simple polygons, in mm, in card coordinates
(origin at the card's lower-left corner, x along the {W:g} mm edge, y along the {H:g} mm edge):

```json
{{"polygons": [[[20, 0], [60, 0], [60, 45], [20, 45]], [[60, 30], [110, 30], [110, 42], [60, 42]]]}}
```

Rules for the outline (a break fails the design):
- every vertex inside the card, [0, {W:g}] x [0, {H:g}] mm;
- each polygon simple (its edges never cross or touch except at shared neighbouring vertices), at least 3
  vertices, at most {MAX_VERTS_PER_POLYGON} vertices, every edge at least {MIN_EDGE_MM:g} mm, area at least {MIN_AREA_MM2:g} mm^2;
- at most {MAX_POLYGONS} polygons and {MAX_VERTS_TOTAL} vertices in total; the closing vertex may be repeated or not;
- polygons may overlap or touch: the frame is their union, and overlapping area counts once. There are no holes;
  build a frame with openings out of several polygons;
- the meshed card must need at most {MAX_NODES:,} nodes (see the mesh below).

Anything else you write (reports, claimed temperatures) is ignored. The grader rebuilds the model from
`frame.json` and this specification only, and never reads numbers you report.

## The card

| Quantity | Value |
|---|---|
| Card outline | {W:g} x {H:g} mm rectangle |
| Card laminate (everywhere) | in-plane conductivity {b['k_w_mk']:g} W/(m K), thickness {b['t_mm']:g} mm, sheet conductance {gb:.6g} W/K |
| Heat frame (where you put it) | {f['material']}: {f['k_w_mk']:g} W/(m K), {f['density_g_cm3']:g} g/cm^3, thickness {f['t_mm']:g} mm, sheet conductance {gf:.6g} W/K |
| Cold wall temperature | {tw:g} C |
| Total dissipation | {total:.4g} W |

Components (each dissipates its power uniformly over its rectangular footprint; coordinates in mm):

| Component | Footprint x range x y range | Power (W) | Max case temperature (C) |
|---|---|---|---|
{comp_rows}

Keep-out zones (no frame material may lie inside them; the laminate still conducts there):

| Keep-out | x range x y range |
|---|---|
{ko_rows}

Wedge-lock clamped edge segments (the only heat exit; `h` is the clamp's conductance per metre of clamped edge):

| Edge | Clamped span (mm) | h (W/(m K)) |
|---|---|---|
{cl_rows}

## The physics the grader solves

A thin-plate model of steady conduction in the card plane. Temperature is uniform through the thickness, so
the 2D field T(x, y) satisfies

    -div( G(x, y) grad T ) = q(x, y)

- G = {gb:.6g} W/K where there is no frame, and {gb:.6g} + {gf:.6g} = {gb + gf:.6g} W/K where the frame is (laminate and frame
  conduct in parallel);
- q = P / A over each component footprint (W/m^2), zero elsewhere;
- on each clamped span: -G dT/dn = h (T - {tw:g} C), a flux per metre of edge;
- every other edge is adiabatic; the faces exchange no heat (no convection or radiation).

A component's **case temperature** is the largest nodal temperature of the solution over its footprint
(boundary included).

## How the grader builds and solves the model (reproduce it exactly with the installed tools)

1. gmsh (Python API, OpenCASCADE kernel): the card outline (a rectangle with extra vertices at every clamp
   end point), each of your polygons, each component footprint and each keep-out as plane surfaces; one
   `occ.fragment` of the card with all the others; each resulting piece is frame if it came from any of your
   polygons, and belongs to component j if it came from that footprint.
2. Mesh: 2D, linear triangles, `Mesh.Algorithm = {inst['mesh']['algorithm']}`, `Mesh.MeshSizeMax = {inst['mesh']['size_max_mm']:g}` (mm),
   `Mesh.MeshSizeMin = 0`, `Mesh.MeshSizeFromCurvature = 0`, one thread, written as MSH 2.2 with physical groups for each
   (frame, component) combination and for each clamped span.
3. `ElmerGrid 14 2 mesh.msh -scale 0.001 0.001 0.001 -out mesh`, then ElmerSolver, `Coordinate System = Cartesian 2D`,
   steady state, the `HeatSolver` with a direct UMFPack solve; `Heat Conductivity` = the sheet conductance above (W/K),
   `Density = 1`, `Heat Source` = P / A (W/m^2), and on each clamped span `Heat Transfer Coefficient` = h and
   `External Temperature` = {tw:g}.
4. The frame area is the summed area of the frame pieces; the frame mass is that area x {f['t_mm']:g} mm x {f['density_g_cm3']:g} g/cm^3.

## Limits (all must hold)

| Check | Limit |
|---|---|
| Case temperature of every component | <= its max case temperature in the table above |
| Frame mass | <= {inst['frame_mass_max_g']:g} g |
| Frame area inside keep-outs | <= {KEEPOUT_TOL_MM2:g} mm^2 |

## Files and tools

- `/app/spec.json`: this task's machine-readable specification (card, frame stock, clamps, components, keep-outs,
  limits, mesh settings). Units: mm, W, C, W/(m K), g, g/cm^3.
- Installed: gmsh with its Python module, Elmer (ElmerGrid, ElmerSolver), CalculiX, Python 3 with numpy and scipy.
  The grader itself is not available to you; build and solve your design yourself before you submit.
"""
