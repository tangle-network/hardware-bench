"""Renders the public task statement for an RF instance. Every model, mesh rule, port and limit the grader
applies is stated here, and /app/kit/rfsim.py is the grader's own simulation file, so a design can be verified
exactly before submission."""
from __future__ import annotations


def _ghz(x):
    return f"{x / 1e9:.3f} GHz"


def render(inst: dict) -> str:
    sub, b, r, s, lim, p = inst["substrate"], inst["board"], inst["rules"], inst["sim"], inst["limits"], inst["ports"]
    pb = lim["passband"]
    kind = inst["kind"]
    if kind == "bandpass":
        title = f"Design a microstrip bandpass filter for {_ghz(pb['f1_hz'])} to {_ghz(pb['f2_hz'])}"
        story = ("A receiver front end needs a planar bandpass filter in front of its low-noise amplifier. It must pass "
                 "the band below with low loss and a good match, and reject the bands on either side.")
    else:
        title = f"Design a microstrip lowpass filter passing up to {_ghz(pb['f2_hz'])}"
        story = ("A transmitter needs a planar lowpass filter after its power amplifier to suppress harmonics. It must "
                 "pass the band below with low loss and a good match, and reject the stopband above it.")
    rows = [
        ("Passband return loss, every frequency sample in "
         f"[{_ghz(pb['f1_hz'])}, {_ghz(pb['f2_hz'])}]", f"-20 log10 abs(S11) >= {pb['rl_min_db']:g} dB"),
        ("Passband insertion loss, same samples", f"-20 log10 abs(S21) <= {pb['il_max_db']:g} dB"),
    ]
    for sb in lim["stopbands"]:
        rows.append((f"Rejection in the {sb['name']} stopband, every sample in [{_ghz(sb['f1_hz'])}, {_ghz(sb['f2_hz'])}]",
                     f"-20 log10 abs(S21) >= {sb['rej_min_db']:g} dB"))
    rows.append(("Passivity, every sample", f"abs(S11)^2 + abs(S21)^2 <= {lim['passivity_max']:g}"))
    table = "\n".join(f"| {a} | {c} |" for a, c in rows)
    return f"""# {title}

{story} You lay it out yourself, as copper rectangles on the stated board. A layout passes only if
**every** limit below holds in the grader's own openEMS (FDTD) simulation of your file.

Task id `{inst['id']}`, difficulty tier `{inst['tier']}`.

## What to deliver

Write `/app/design/layout.json`:

```json
{{"units": "mm", "rects": [[x0, y0, x1, y1], [x0, y0, x1, y1]]}}
```

Each rectangle is a piece of top-layer copper, in mm, with x along the board length (port 1 at x = 0, port 2 at
x = {b['L_mm']:g}) and y across it. Rectangles may overlap; the copper is their union. Nothing else you write
(reports, claimed results, S-parameter files) is read: the grader rebuilds the model from `layout.json` and this
spec, and never trusts numbers you report.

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

The grader adds the two feed lines outside the board; your copper must connect to them at the board edge.
The width and gap rules are checked on the rasterised layout (cells of {r['grid_mm']:g} mm); the board-edge cells
touching a feed line count as connected to it. A layout that breaks any rule scores 0 without simulation.

## How the grader simulates (exactly `/app/kit/rfsim.py`)

- openEMS FDTD, units mm. Mesh: x lines every {r['grid_mm']:g} mm from -{s['feed_mm']:g} to {b['L_mm']:g} + {s['feed_mm']:g} mm;
  y lines every {r['grid_mm']:g} mm across the board, then graded outward (ratio {s['grade_ratio']:g}, cells up to
  {s['side_cap_mm']:g} mm) for {s['side_mm']:g} mm beyond each board edge; z: {s['sub_cells']} equal cells through the
  substrate, then graded (ratio {s['grade_ratio']:g}, up to {s['air_cap_mm']:g} mm) for {s['air_mm']:g} mm of air.
  The mesh is the same for every layout on this task.
- Substrate fills x in [-{s['feed_mm']:g}, {b['L_mm']:g} + {s['feed_mm']:g}], y in [-{s['side_mm']:g}, {b['W_mm']:g} + {s['side_mm']:g}];
  dielectric loss as a constant conductivity kappa = 2 pi f_t eps0 er tand with f_t = {_ghz(sub['f_tand_hz'])}.
- Boundaries: PML (8 cells) at both x ends, Mur absorbing on the y sides and the top, perfect conductor at z = 0.
- Ports: openEMS microstrip ports (`AddMSLPort`) on the feed lines, 50-ohm reference, excitation {s['feed_shift_mm']:g} mm in
  from each x end, measurement plane {s['meas_before_board_mm']:g} mm outside each board edge. Port 1 is excited.
- Excitation: Gaussian pulse covering {_ghz(s['f_min_hz'])} to {_ghz(s['f_max_hz'])}; the run is exactly
  {s['max_timesteps']} timesteps (no energy end criterion, so the result never depends on machine speed). 4 threads.
  A layout that rings longer than that is truncated: high-Q designs pay for it in their S-parameters.
- S11 and S21 are evaluated at {s['n_freq']} evenly spaced frequencies from {_ghz(s['f_min_hz'])} to {_ghz(s['f_max_hz'])};
  each limit is checked on every sample inside its band.

## Limits (all must hold)

| Check | Limit |
|---|---|
{table}

## Files and tools

- `/app/spec.json`: this task's full machine-readable spec (board, ports, rules, simulation settings, limits).
- `/app/kit/rfsim.py`: the grader's simulation, unchanged. `python3 /app/kit/rfsim.py --spec /app/spec.json
  --design /app/design --out /tmp/run1` checks the layout rules, simulates (a few minutes on 4 cores) and writes
  `sparams.json` and `sparams.csv` (frequency, S11 dB, S21 dB). `--check-only` checks the rules without simulating.
- Installed: openEMS with its Python bindings (CSXCAD, openEMS), Python 3 with numpy and scipy.
- Each simulation costs minutes, so budget them: synthesise first, then tune.
"""
