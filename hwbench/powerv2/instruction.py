"""Renders the public task statement for a v2 power instance. States the objective, the reference point, the
reward formula, every physics model and every PVT/Monte Carlo feasibility rule the grader applies."""
from __future__ import annotations

from . import pvt
from .instruction_wave1 import wave1_models


def _si(x, unit, digits=3):
    for scale, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")):
        if abs(x) >= scale or scale == 1e-12:
            return f"{x / scale:.{digits}g} {prefix}{unit}"
    return f"{x:g} {unit}"


def render(inst: dict) -> str:
    c = inst["controller"]
    e0, f0, c0 = inst["reference_point"]
    t = pvt.TOLERANCES
    lim = [
        ("Output regulation, half and full load, every input voltage and PVT corner", f"|Vout_avg - {inst['vout']:g} V| <= {inst['reg_tol'] * 100:g} %"),
        ("Output ripple, peak-to-peak, full load, every input voltage and PVT corner", f"<= {_si(inst['ripple_pp_max'], 'V')}"),
        ("Load-step undershoot (50 % -> 100 % load) and release overshoot (100 % -> 50 %)", f"<= {_si(inst['dev_max'], 'V')}"),
        ("Settling time after each step (one-period moving average within +/-1 % of final)", f"<= {_si(inst['settle_max'], 's')}"),
        ("Start-up overshoot above the target", f"<= {_si(inst['startup_overshoot_max'], 'V')}"),
        ("Efficiency at Vin_nom, full load, nominal tolerances", f">= {inst['eff_min'] * 100:.1f} %"),
        ("Loop phase margin, worst of Vin_min/Vin_max x full/10 % load", f">= {inst['pm_min']:g} deg"),
        ("Loop gain margin, same four points", f">= {inst['gm_min']:g} dB"),
        ("Crossover frequency, same four points", f"<= {inst['fc_max_ratio']:g} x fsw"),
        ("Peak core flux density (any time, incl. start-up, with hot-core Bsat derating)", f"<= {inst['bsat_derate']:g} x Bsat(T_core)"),
        ("Winding fill (copper + insulation area / window area)", "<= 0.40"),
        ("Inductor temperature rise above ambient", f"<= {inst['dt_ind_max']:g} C"),
        ("MOSFET junction temperature, both FETs (electro-thermal fixed point)", f"<= {inst['tj_max']:g} C"),
        ("Capacitor ripple current per part", "<= its rating"),
        ("Voltage rating of every capacitor and FET", f">= {inst['v_derate']:g} x the highest voltage it sees"),
        ("Board footprint: inductor + both FETs + all capacitors", f"<= {inst['footprint_max']:g} mm^2"),
        ("Inductor (core) height", f"<= {inst['height_max']:g} mm"),
        ("Monte Carlo component-tolerance yield", f">= {inst['mc_yield_floor'] * 100:g} % over {inst['mc_samples']} seeded samples"),
    ]
    rows = "\n".join(f"| {a} | {b} |" for a, b in lim)
    corner_rows = "\n".join(
        f"| {v['name']} | {v['vin']:g} V | {v['ta']:g} C | {v['dL']:+.0%} | {v['dC']:+.0%} | {v['dESR']:+.0%} | {v['dRds']:+.0%} | {v['dR']:+.0%} / {v['dCc']:+.0%} |"
        for v in pvt.corners(inst))
    return f"""# Design a robust {inst['vin_nom']:g} V to {inst['vout']:g} V, {inst['iout']:g} A synchronous buck converter

You are the power engineer on a board that needs a point-of-load converter. The controller IC is fixed. You choose
the switching frequency, the power stage parts from the approved catalog, wind the inductor yourself on a ferrite
core, and design the feedback and compensation network.

**Your objective is to maximise quality Q** — the single-point hypervolume of your design over full-load efficiency,
board footprint and BOM cost against the fixed reference point below — **subject to passing every feasibility limit**
at nominal conditions, across four PVT corners, and in a {inst['mc_samples']}-sample Monte Carlo tolerance check.

Task id `{inst['id']}`, difficulty tier `{inst['tier']}`.

## Objective and score

For a design that passes every check:
- Efficiency `eff`: simulated full-load efficiency at `{inst['vin_nom']:g} V` input and nominal ambient/tolerances,
  including conduction, switching overlap, Coss, reverse recovery, gate drive, core loss and AC/DC winding loss.
- Footprint `fp` (mm^2): core footprint + both MOSFET footprints + every capacitor's footprint x count.
- BOM cost `cost` (USD): catalog price of the core set + both MOSFETs + every capacitor x count (magnet wire and the
  compensation network carry no catalog price).

**Reference point** (stated exactly):
- Efficiency `e0 = {e0:.6g}` ({e0 * 100:.2f} %)
- Footprint `f0 = {f0:.6g} mm^2`
- BOM cost `c0 = ${c0:.6f}`

Single-point hypervolume against `(e0, f0, c0)`:
```
Q = ((eff - e0) / (1 - e0)) * ((f0 - fp) / f0) * ((c0 - cost) / c0)
```
A design with `eff <= e0`, `fp >= f0` or `cost >= c0` has `Q <= 0` and scores 0. The generator's textbook reference
design achieves `Q_ref = {inst['q_ref']:.9g}`. The verifier holds a hidden best-known quality `Q_best` (from a
20,000-evaluation NSGA-II search, recorded in the instance; never visible during your run). Your reward is

```
reward = clip((Q - Q_ref) / (Q_best - Q_ref), 0, 1)
```

So the reference design itself scores reward 0 (feasible, gap 0), and matching or beating the best known scores 1.
**Any design that fails any check below scores reward 0**, regardless of its efficiency, size or cost.

## What to deliver

Write two files into `/app/design/`:

1. `/app/design/design.json`
```json
{{
  "fsw_hz": 500000,
  "inductor": {{"core": "<core id from catalog>", "turns": 6, "gap_mm": 0.25, "wire": "<wire id>", "strands": 3}},
  "high_side": "<mosfet id>",
  "low_side": "<mosfet id>",
  "output_caps": [{{"part": "<cap id>", "count": 4}}],
  "input_caps":  [{{"part": "<cap id>", "count": 2}}]
}}
```
2. `/app/design/compensator.cir`: the feedback divider and compensation network as SPICE element lines,
   **R and C only**, one element per line: `<name> <node1> <node2> <value>`. Ports: `vout` (the sensed
   output), `fb` (error-amplifier inverting input), `comp` (error-amplifier output), `0` (ground). You may add
   internal nodes. 1-16 elements; R in [1 ohm, 100 Mohm], C in [1 pF, 10 uF].

Anything else you write (reports, claimed results) is ignored. The grader rebuilds every model from these two
files and the catalog, and never reads numbers you report.

## Operating conditions and feasibility envelope

| Quantity | Value |
|---|---|
| Input voltage | {inst['vin_min']:g} V min, {inst['vin_nom']:g} V nominal, {inst['vin_max']:g} V max |
| Output | {inst['vout']:g} V at up to {inst['iout']:g} A |
| Ambient temperature | {inst['ta_min']:g} C min, {inst['ta_nom']:g} C nominal, {inst['ta_max']:g} C max |
| Switching frequency | your choice in [{inst['fsw_min'] / 1e3:g} kHz, {inst['fsw_max'] / 1e3:g} kHz] |
| Source | ideal {inst['vin_nom']:g} V-class supply behind {_si(inst['source_l'], 'H')} and {_si(inst['source_r'], 'ohm')} |

**PVT corners.** In addition to the nominal point (`{inst['vin_nom']:g} V`, `{inst['ta_nom']:g} C`, zero tolerances),
every check except nominal efficiency must hold at all four corners:

| Corner | Vin | Ta | Inductor L | Bank C | Bank ESR | FET Rds(on) | Comp R / Comp C |
|---|---|---|---|---|---|---|---|
{corner_rows}

**Monte Carlo yield.** The grader draws {inst['mc_samples']} seeded samples (uniform `Vin` in
[{inst['vin_min']:g}, {inst['vin_max']:g}] V, uniform `Ta` in [{inst['ta_min']:g}, {inst['ta_max']:g}] C, independent
uniform component tolerances: L +/-{t['inductor']:.0%}, C +/-{t['capacitance']:.0%}, ESR +/-{t['esr']:.0%},
Rds(on) 0..+{t['rds_on']:.0%}, compensator R +/-{t['resistor']:.0%} and C +/-{t['comp_cap']:.0%}). At least
{inst['mc_yield_floor'] * 100:g} % of the samples must pass every check.

## Limits (all must hold)

| Check | Limit |
|---|---|
{rows}

{wave1_models(inst)}

## Temperature and tolerance models added in v2

- **MOSFET on-resistance and electro-thermal fixed point.** Catalog `rds_on` is at 25 C. The temperature coefficient is
  `alpha_rds = ({inst['rds_hot_factor']:g} - 1) / 75 = {(inst['rds_hot_factor'] - 1) / 75:.6g} /C`, so
  `Rds(Tj) = Rds_25 * (1 + alpha_rds * (Tj - 25))`. For each point, the grader runs a switching transient at trial
  resistances for `Tj = Ta + {pvt.TRIAL_DT:g} C`, takes the simulated switch+diode dissipation `P_cond`, adds the
  temperature-independent FET losses `P_fixed = P_overlap + P_coss + P_qrr` (high side) or `0` (low side), and solves
  `Tj = Ta + Rth_ja * (P_cond * Rds(Tj)/R_trial + P_fixed)` in closed form. Nominal and PVT corners re-simulate once
  at the converged `Rds(Tj)`; each Monte Carlo sample solves the fixed point from its single transient. A design
  whose thermal feedback diverges fails `tj_high_side` / `tj_low_side`.
- **Winding and core temperature.** Winding DC resistance follows
  `Rdc(T_core) = Rdc_100C * (1 + {pvt.ALPHA_CU:g} * (T_core - 100))`, iterated with the inductor temperature rise
  `(P_cu + P_core) * 53 * Ve[cm^3]^-0.54`. Ferrite saturation flux density derates above 100 C as
  `Bsat(T_core) = Bsat_100C * (1 - {pvt.ALPHA_BS:g} * max(0, T_core - 100))`.
- **Capacitors.** DC-bias derating is identical to wave 1; tolerance scales the resulting bank capacitance and ESR.
- **Determinism.** Every reported float in `metrics.json` is rounded to 9 significant digits so re-grading a
  submission gives bit-identical numbers.

## Catalog and tools

- `/app/spec.json`: this task's full machine-readable public spec, including the catalog (`parts`: cores with their
  material, wires, MOSFETs, capacitors), limits, tolerances and reference point. Units: core dimensions in mm, mm^2,
  mm^3; capacitance F; charge C.
- `/app/kit/controller.lib`: the controller model.
- Installed: ngspice, Python 3 with numpy/scipy/matplotlib. Simulate your own design before you submit; the grader
  is not available to you.
"""
