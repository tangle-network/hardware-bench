"""Renders the public task statement for a v2 RF inverse-design instance."""
from __future__ import annotations

from . import robust


def _ghz(x):
    return f"{x / 1e9:.3f} GHz"


def render(inst: dict) -> str:
    sub, b, r, s, lim, p = inst["substrate"], inst["board"], inst["rules"], inst["sim"], inst["limits"], inst["ports"]
    pb = lim["passband"]
    kind = inst["kind"]
    if kind == "bandpass":
        title = f"Inverse-design a microstrip bandpass filter for {_ghz(pb['f1_hz'])} to {_ghz(pb['f2_hz'])}"
    else:
        title = f"Inverse-design a microstrip lowpass filter passing up to {_ghz(pb['f2_hz'])}"
    rows = [
        ("Passband S21 floor, every frequency sample in "
         f"[{_ghz(pb['f1_hz'])}, {_ghz(pb['f2_hz'])}]", f"S21 >= {-pb['il_max_db']:g} dB"),
        ("Passband S11 ceiling, same samples", f"S11 <= {-pb['rl_min_db']:g} dB"),
    ]
    for sb in lim["stopbands"]:
        rows.append((f"{sb['name']} stopband S21 ceiling, every sample in [{_ghz(sb['f1_hz'])}, {_ghz(sb['f2_hz'])}]",
                     f"S21 <= {-sb['rej_min_db']:g} dB"))
    rows.append(("Passivity, every sample", f"abs(S11)^2 + abs(S21)^2 <= {lim['passivity_max']:g}"))
    table = "\n".join(f"| {a} | {c} |" for a, c in rows)
    return f"""# {title}

You are the RF engineer designing a planar microstrip filter. There is **no fixed topology**: you submit free-form
copper rectangles on the stated substrate and board, and your layout is simulated from scratch in openEMS (FDTD).

**Your objective is to maximise Q**, the worst-case margin (in dB) of your nominal layout to the S-parameter mask
below, **subject to passing the mask at nominal conditions, at four substrate/etch tolerance corners, and under a
2x planar mesh refinement**.

Task id `{inst['id']}`, difficulty tier `{inst['tier']}`.

## Objective and reward

For each frequency sample in the passband, the margins are `S21 - (-{pb['il_max_db']:g})` and
`{-pb['rl_min_db']:g} - (-S11)` (in dB); for each sample in a stopband, the margin is
`(-S21) - rejection_limit`. **Q is the minimum of these margins across all mask samples at nominal substrate and
etch.** We score worst-case dB margin rather than an integrated average so a single narrow stopband resonance or
return-loss spike cannot be averaged away: Q >= 0 if and only if the nominal mask is met, and raising Q widens the
guard band on the tightest point of the mask.

- `Q_ref = {inst['q_ref']:.9g} dB` is the margin of the generator's textbook reference layout.
- The verifier holds a hidden best-known margin `Q_best` from a genetic-algorithm search over free-form layouts
  seeded with that textbook reference (search budget recorded in the instance; `Q_best` is never visible to you).

```
reward = clip((Q - Q_ref) / (Q_best - Q_ref), 0, 1)
```

The textbook reference scores reward 0; matching or beating `Q_best` scores 1. **Any layout that fails any mask,
corner, or mesh check below scores reward 0.**

## What to deliver

Write `/app/design/layout.json`:

```json
{{"units": "mm", "rects": [[x0, y0, x1, y1], [x0, y0, x1, y1]]}}
```

Each rectangle is a piece of top-layer copper, in mm, with x along the board length (port 1 at x = 0, port 2 at
x = {b['L_mm']:g}) and y across it. Rectangles may overlap; the copper is their union. Nothing else you write
(reports, claimed results, S-parameter files) is read: the grader rebuilds the model from `layout.json` and the spec.

## Board and layout rules

| Rule | Value |
|---|---|
| Substrate | {sub['name']}: relative permittivity {sub['er']:g}, thickness {sub['h_mm']:g} mm, loss tangent {sub['tand']:g} |
| Copper | zero-thickness perfect conductor on top; solid ground plane (perfect conductor) under the substrate; no vias |
| Board outline | x in [0, {b['L_mm']:g}] mm, y in [0, {b['W_mm']:g}] mm; every rectangle must lie inside it |
| Grid | every coordinate a multiple of {r['grid_mm']:g} mm |
| Minimum copper width | {r['min_width_mm']:g} mm: every copper cell must lie inside a {r['min_width_mm']:g} x {r['min_width_mm']:g} mm all-copper square |
| Minimum gap | {r['min_gap_mm']:g} mm: every empty board cell must lie inside a {r['min_gap_mm']:g} x {r['min_gap_mm']:g} mm all-empty square (outside the board counts as empty, except the feed lines) |
| Rectangles | 1 to {r['max_rects']} |
| Port 1 | 50-ohm feed line meeting the board edge x = 0 over y in [{p['p1']['y_lo_mm']:g}, {p['p1']['y_hi_mm']:g}] mm |
| Port 2 | 50-ohm feed line meeting the board edge x = {b['L_mm']:g} over y in [{p['p2']['y_lo_mm']:g}, {p['p2']['y_hi_mm']:g}] mm |

The width and gap rules are checked on the submitted raster; a layout that breaks any rule scores 0 without simulation.

## Robustness corners and mesh check

All mask checks (except the passivity bound, which is checked everywhere) must hold at nominal conditions and at
all four corners below:

| Corner | Substrate er | Substrate h | Copper etch bias |
|---|---|---|---|
| `er_lo_h_lo` | {sub['er'] * (1 - robust.ER_TOL):.5g} (-{robust.ER_TOL:.0%}) | {sub['h_mm'] * (1 - robust.H_TOL):.5g} mm (-{robust.H_TOL:.0%}) | 0 |
| `er_hi_h_hi` | {sub['er'] * (1 + robust.ER_TOL):.5g} (+{robust.ER_TOL:.0%}) | {sub['h_mm'] * (1 + robust.H_TOL):.5g} mm (+{robust.H_TOL:.0%}) | 0 |
| `etch_plus_1` | {sub['er']:g} | {sub['h_mm']:g} mm | +1 grid cell dilation (3x3) |
| `etch_minus_1` | {sub['er']:g} | {sub['h_mm']:g} mm | -1 grid cell erosion (3x3) |

The etch bias applies 3x3 morphological dilation or erosion to the copper raster inside the board, holding the
port-edge contact rows fixed to the stated feed width. A corner whose etched copper disconnects the two ports fails
without simulation.

**Mesh refinement:** the grader also simulates your nominal layout on a mesh with `grid_mm / 2` = {r['grid_mm'] / 2:g} mm
lines in x and y (4x the board-plane cells; substrate z cells unchanged). The shift `|Q_nominal - Q_refined|` must
be `<= {inst['mesh_slack_db']:g} dB` (the {inst['tier']} tier slack).

## How the grader simulates (exactly `/app/kit/rfsim.py`)

- openEMS FDTD, units mm. Mesh: x lines every {r['grid_mm']:g} mm from -{s['feed_mm']:g} to {b['L_mm']:g} + {s['feed_mm']:g} mm;
  y lines every {r['grid_mm']:g} mm across the board, then graded outward (ratio {s['grade_ratio']:g}, cells up to
  {s['side_cap_mm']:g} mm) for {s['side_mm']:g} mm beyond each board edge; z: {s['sub_cells']} equal cells through the
  substrate, then graded (ratio {s['grade_ratio']:g}, up to {s['air_cap_mm']:g} mm) for {s['air_mm']:g} mm of air.
- Substrate fills x in [-{s['feed_mm']:g}, {b['L_mm']:g} + {s['feed_mm']:g}], y in [-{s['side_mm']:g}, {b['W_mm']:g} + {s['side_mm']:g}];
  dielectric loss as a constant conductivity kappa = 2 pi f_t eps0 er tand with f_t = {_ghz(sub['f_tand_hz'])}.
- Boundaries: PML (8 cells) at both x ends, Mur absorbing on the y sides and the top, perfect conductor at z = 0.
- Ports: openEMS microstrip ports (`AddMSLPort`) on the feed lines, 50-ohm reference, excitation {s['feed_shift_mm']:g} mm in
  from each x end, measurement plane {s['meas_before_board_mm']:g} mm outside each board edge. Port 1 is excited.
- Excitation: Gaussian pulse covering {_ghz(s['f_min_hz'])} to {_ghz(s['f_max_hz'])}; the run is exactly
  {s['max_timesteps']} timesteps (`end_criteria = 0`, so the result never depends on machine speed). 4 threads per run;
  nominal, the 4 corners and the refined-mesh run execute concurrently across the box's CPUs.
- S11 and S21 are evaluated at {s['n_freq']} evenly spaced frequencies from {_ghz(s['f_min_hz'])} to {_ghz(s['f_max_hz'])}.
- All reported floats in `metrics.json` are rounded to 9 significant digits so re-grades are bit-identical.

## Limits (all must hold)

| Check | Limit |
|---|---|
{table}

## Files and tools

- `/app/spec.json`: this task's public machine-readable spec (board, ports, rules, simulation settings, mask,
  tolerances and `Q_ref`; `Q_best` is withheld).
- `/app/kit/rfsim.py`: the wave-1 openEMS simulation, unchanged. `python3 /app/kit/rfsim.py --spec /app/spec.json
  --design /app/design --out /tmp/run1` checks the layout rules, simulates, and writes `sparams.json` and
  `sparams.csv`. `--check-only` checks the rules without simulating.
- Installed: openEMS with its Python bindings (CSXCAD, openEMS), Python 3 with numpy and scipy.
- Each graded run costs minutes (median ~68 s per openEMS run at 4 threads); synthesise first, then tune.
"""
