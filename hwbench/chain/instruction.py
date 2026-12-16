"""Task statement for the chained converter job: the DC-DC statement with the board stages added."""
from __future__ import annotations

import json

from ..power import instruction as power_instruction
from . import board, grade


def render(inst: dict) -> str:
    b = inst["board"]
    text = power_instruction.render(inst)
    head, sep, rest = text.partition("\n## Catalog and tools")
    head = head.replace(f"# Design a {inst['vin_nom']:g} V", f"# Design and lay out a {inst['vin_nom']:g} V", 1)
    head = head.replace("Write two files into `/app/design/`:", "Write three files into `/app/design/` (the third, `board.json`, is described under *Board stages*):", 1)
    head = head.replace("Efficiency at Vin_nom, full load (definition below)",
                        "Efficiency at Vin_nom, full load, including board copper loss (definition below)", 1)
    head = head.replace("MOSFET junction temperature, both FETs",
                        "MOSFET junction temperature on the board, both FETs (Board stages)", 1)
    head = head.replace("**Junction temperatures**: Tj = Ta + P x Rth_ja, with",
                        "**FET dissipation** (used by the board stage), with", 1)
    example = {"layers": 4, "copper_oz": [2, 1, 1, 2], "trace_width_mm": 4.0,
               "placement": {"hs": {"x": 12.0, "y": 20.0}, "ls": {"x": 12.0, "y": 12.0}, "inductor": {"x": 24.0, "y": 16.0}},
               "vias": {"hs": 12, "ls": 12}}
    board_md = f"""
## Board stages

The converter sits on a {b['W']:g} mm x {b['H']:g} mm, 1.6 mm FR4 board that it shares with a microcontroller.
After the converter stage above, the grader (1) adds the DC copper loss of the power path and (2) solves the board's
steady temperature field in Elmer with every part's loss as a heat source. The FET junction temperatures come from that
field, not from a datasheet Rth_ja.

`/app/design/board.json`:
```json
{json.dumps(example, indent=2)}
```
- `layers` in {b['layers_allowed']}; `copper_oz` lists one weight per layer, each in {b['oz_allowed']} (1 oz = {board.OZ_MM * 1000:g} um).
- `placement`: pad centre (mm, origin at the board's lower-left corner) of the high-side FET, the low-side FET and the inductor.
  Each pad is a square of the part's catalog footprint area (inductor: the core's footprint).
- `vias`: plated thermal vias under each FET pad, integers in [0, {b['via_max_per_pad']}] ({board.VIA_DRILL_MM:g} mm drill, {board.VIA_PLATE_MM * 1000:g} um plating).
- `trace_width_mm` in [{b['trace_width_min_mm']:g}, {b['trace_width_max_mm']:g}]: width of the top-layer power traces.

Fixed on the board: the microcontroller pad, {b['mcu']['side']:g} mm square centred at ({b['mcu']['x']:g}, {b['mcu']['y']:g}) mm,
dissipating {b['mcu']['power']:g} W; the input terminal at ({b['in_terminal']['x']:g}, {b['in_terminal']['y']:g}) mm and the output
terminal at ({b['out_terminal']['x']:g}, {b['out_terminal']['y']:g}) mm. Every pad, including the MCU's, keeps at least
{b['keepout_mm']:g} mm edge to edge from every other pad and from the board edge.

**Copper loss.** Three top-layer traces of your width and the top layer's copper thickness, resistivity {grade.RHO_TRACE:g} ohm m,
each routed Manhattan between centres: input terminal -> high-side pad carrying Iout x Vout / Vin_nom; the midpoint of the two
FET pads -> inductor pad carrying Iout; inductor pad -> output terminal carrying Iout. Loss = sum of I^2 R. Efficiency =
P_out / (P_in,total of the converter stage + copper loss).

**Board thermal (Elmer, steady state).** The board is a 3D slab with homogenized conductivity: in-plane
k_xy = ({board.K_CU:g} x sum(t_cu) + {board.K_FR4:g} x (1.6 mm - sum(t_cu))) / 1.6 mm W/m/K, through-plane k_z = {board.K_FR4:g} W/m/K;
under each FET pad the full-thickness column has k_z = {board.K_FR4:g} + n_via x {board.K_CU:g} x A_via / A_pad, A_via the via's
plating annulus. Each pad injects its heat as a uniform flux on the top face: high side and low side their dissipation
from the converter stage, the inductor {b['inductor_board_fraction']:g} x its core + copper loss plus all trace copper loss,
the MCU its fixed power. All other top faces convect with h = {b['h_top']:g} W/m^2/K, bottom faces with h = {b['h_bottom']:g} W/m^2/K,
to Ta = {inst['ta']:g} C; the edges are adiabatic. Mesh: gmsh tetrahedra, size {b['mesh_mm']:g} mm.
A pad's temperature is the hottest mesh node on it. Tj = T_pad + P x Rth_jb with Rth_jb = 33 / footprint[mm^2] C/W.

**Board limits.**

| Check | Limit |
|---|---|
| FET junction temperature on the board, both FETs | <= {inst['tj_max']:g} C |
| MCU pad temperature | <= {b['mcu']['t_max']:g} C |
| Board copper cost: {b['cost_per_oz_layer']:g} USD per oz per layer + {b['cost_per_via']:g} USD per via | <= {b['copper_cost_max']:g} USD |

The board stage's model (gmsh + Elmer) is installed; `ElmerGrid` and `ElmerSolver` are on PATH.
"""
    return head + board_md + sep + rest
