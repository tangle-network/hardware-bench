"""Renders the public task statement for a DC-DC instance. Every model the grader applies is stated
here, so a competent engineer can verify a design with their own simulation before submitting."""
from __future__ import annotations


def _si(x, unit, digits=3):
    for scale, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")):
        if abs(x) >= scale or scale == 1e-12:
            return f"{x / scale:.{digits}g} {prefix}{unit}"
    return f"{x:g} {unit}"


def render(inst: dict) -> str:
    c = inst["controller"]
    tier = inst["tier"]
    lim = [
        ("Output regulation, half and full load, every input voltage", f"|Vout_avg - {inst['vout']:g} V| <= {inst['reg_tol'] * 100:g} %"),
        ("Output ripple, peak-to-peak, full load, every input voltage", f"<= {_si(inst['ripple_pp_max'], 'V')}"),
        ("Load-step undershoot (50 % -> 100 % load) and release overshoot (100 % -> 50 %)", f"<= {_si(inst['dev_max'], 'V')}"),
        ("Settling time after each step (one-period moving average within +/-1 % of final)", f"<= {_si(inst['settle_max'], 's')}"),
        ("Start-up overshoot above the target", f"<= {_si(inst['startup_overshoot_max'], 'V')}"),
        ("Efficiency at Vin_nom, full load (definition below)", f">= {inst['eff_min'] * 100:.1f} %"),
        ("Loop phase margin, worst of Vin_min/Vin_max x full/10 % load", f">= {inst['pm_min']:g} deg"),
        ("Loop gain margin, same four points", f">= {inst['gm_min']:g} dB"),
        ("Crossover frequency, same four points", f"<= {inst['fc_max_ratio']:g} x fsw"),
        ("Peak core flux density (any time, any input voltage, incl. start-up)", f"<= {inst['bsat_derate']:g} x Bsat(100 C) of the material"),
        ("Winding fill (copper + insulation area / window area)", "<= 0.40"),
        ("Inductor temperature rise", f"<= {inst['dt_ind_max']:g} C"),
        ("MOSFET junction temperature, both FETs", f"<= {inst['tj_max']:g} C at Ta = {inst['ta']:g} C"),
        ("Capacitor ripple current per part", "<= its rating"),
        ("Voltage rating of every capacitor and FET", f">= {inst['v_derate']:g} x the highest voltage it sees"),
        ("Board footprint: inductor + both FETs + all capacitors", f"<= {inst['footprint_max']:g} mm^2"),
        ("Inductor (core) height", f"<= {inst['height_max']:g} mm"),
    ]
    rows = "\n".join(f"| {a} | {b} |" for a, b in lim)
    return f"""# Design a {inst['vin_nom']:g} V to {inst['vout']:g} V, {inst['iout']:g} A synchronous buck converter

You are the power engineer on a board that needs a point-of-load converter. The controller IC is
already chosen. You choose the switching frequency, the power stage parts from the approved catalog,
wind the inductor yourself on a ferrite core, and design the feedback and compensation network.
A design passes only if **every** limit below holds in the grader's own simulation.

Task id `{inst['id']}`, difficulty tier `{tier}`.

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

## Operating conditions

| Quantity | Value |
|---|---|
| Input voltage | {inst['vin_min']:g} V min, {inst['vin_nom']:g} V nominal, {inst['vin_max']:g} V max |
| Output | {inst['vout']:g} V at up to {inst['iout']:g} A |
| Ambient | {inst['ta']:g} C |
| Switching frequency | your choice in [{inst['fsw_min'] / 1e3:g} kHz, {inst['fsw_max'] / 1e3:g} kHz] |
| Source | ideal {inst['vin_nom']:g} V-class supply behind {_si(inst['source_l'], 'H')} and {_si(inst['source_r'], 'ohm')} |

## The controller (fixed)

`/app/kit/controller.lib` is the controller's SPICE model, exactly as the grader uses it. It is a voltage-mode
controller: Vref = {c['vref']:g} V with a {c['t_ss'] * 1e3:g} ms linear soft start; an error amplifier with
A0 = {c['ea_a0']:g}, GBW = {_si(c['ea_gbw'], 'Hz')}, and a voltage output (COMP) clamped to [{c['comp_min']:g} V,
{c['ramp_valley'] + c['dmax'] * c['ramp_pp']:g} V]; a sawtooth PWM with valley {c['ramp_valley']:g} V and
amplitude {c['ramp_pp']:g} V (duty = (COMP - {c['ramp_valley']:g}) / {c['ramp_pp']:g}, max {c['dmax']:g}); a fixed
{c['t_dead'] * 1e9:g} ns dead time on both edges; ideal 5 V gate drive. The non-inverting input is Vref; your network
sets the output voltage and the loop dynamics. The grader instantiates it as
`Xea fb comp hwb_ea` and `Xpwm comp sw ghs gls hwb_pwm FSW=<your fsw>`.

## How the grader evaluates a design

**Switching transient** (ngspice, cycle by cycle) at each of Vin_min, Vin_nom, Vin_max. Power stage: the two
FETs as ideal switches with on-resistance = catalog Rds(on) x {inst['rds_hot_factor']:g} (hot), each with its body
diode (drop = catalog vf at {inst['iout']:g} A); your inductor (L and DC resistance as defined below); the input and
output capacitor banks as C (DC-bias derated), ESR and ESL in series. Load: a resistor drawing 50 % load from t = 0;
an electronic load adds the other 50 % at t1 = {(c['t_ss'] + 0.5e-3) * 1e3:g} ms (slew {inst['step_slew_a_per_s'] / 1e6:g} A/us)
and removes it at t2 = t1 + 0.6 ms; the run ends at t2 + 0.4 ms. Steady-state windows are the 0.2 ms before t1
(half load) and before t2 (full load). Undershoot/overshoot are measured on the raw output against the preceding
steady value; settling uses a one-period trailing average within the 0.35 ms after each step.

**Loop gain** at Vin_min and Vin_max, each at full load and at 10 % load, from the state-space-averaged buck:
duty-controlled source d x Vin, series resistance D x Rds_hs + (1 - D) x Rds_ls (hot) + inductor DCR, D = Vout/Vin,
your inductor, the output bank, a resistive load, the `hwb_ea_dc` amplifier and your network, broken with a series
AC voltage source between the output and your network's `vout` port: T(f) = -V(output)/V(vout port), 10 Hz to fsw.
Phase margin is 180 deg + the phase at the last unity-gain crossing, and the phase must stay above -180 deg at every
frequency where |T| > 1. Gain margin is -|T| in dB where the phase first falls through -180 deg above crossover
(99 dB if it never does).

**Inductor** (core: Ae, le, window area Aw, window height hw, mean length per turn MLT; material: mu_r, Bsat, Steinmetz k, alpha, beta):
- L = mu0 N^2 Ae F / (lg + le / mu_r), fringing F = 1 + (lg / sqrt(Ae)) ln(2 hw / lg), lg = gap_mm (total gap)
- B_peak = mu0 N I_peak / (lg + le / mu_r) with I_peak the largest |inductor current| in any transient run
- DC resistance at 100 C: R_dc = 2.30e-8 ohm m x N x MLT / (strands x pi d^2 / 4), d the bare wire diameter
- fill = N x strands x pi d_ins^2 / 4 / Aw
- core loss = k f^alpha B_ac^beta x Ve, B_ac = L dI / (2 N Ae), dI the peak-to-peak ripple at Vin_nom full load (W, SI units)
- copper loss = R_dc (I_dc^2 + F_skin I_ripple_rms^2), F_skin = 1 if d <= 2 delta, else d / (4 delta) + 0.25, delta = 75 um x sqrt(1 MHz / fsw)
- temperature rise = (core + copper loss) x 53 x Ve[cm^3]^-0.54 C/W

**Efficiency** at Vin_nom, full load = P_out / (P_in,sim + P_core + P_ac,copper + P_overlap + P_coss + P_qrr + P_gate), where
P_in,sim is the simulated input power (it already contains conduction, dead-time diode, DCR and ESR losses) and
- P_overlap = 0.5 Vin fsw (I_valley t_on + I_peak t_off) for the high-side FET, t = (Qgd + Qgs/2) / Ig,
  Ig,on = (5 V - Vplateau) / ({inst['driver']['rdrv']:g} ohm + Rg), Ig,off = Vplateau / ({inst['driver']['rdrv']:g} ohm + Rg)
- P_coss = 0.5 (Coss_hs + Coss_ls) Vin^2 fsw;  P_qrr = Qrr_ls Vin fsw;  P_gate = (Qg_hs + Qg_ls) Vin fsw (gate drive is fed from Vin)

**Junction temperatures**: Tj = Ta + P x Rth_ja, with P_hs = simulated high-side dissipation + P_overlap + P_coss + P_qrr
and P_ls = simulated low-side dissipation (switch + body diode).

**Capacitors**: C_eff = C x (1 - bias x Vdc / Vrated) per part (Vdc = Vout for the output bank, Vin_max for the input bank);
bank ripple current is shared among parts in proportion to 1/ESR.

## Limits (all must hold)

| Check | Limit |
|---|---|
{rows}

## Catalog and tools

- `/app/spec.json`: this task's full machine-readable spec, including the catalog (`parts`: cores with their
  material, wires, MOSFETs, capacitors) and every limit. Units: core dimensions in mm, mm^2, mm^3; capacitance F; charge C.
- `/app/kit/controller.lib`: the controller model.
- Installed: ngspice, Python 3 with numpy/scipy/matplotlib. Simulate your own design before you submit; the grader
  is not available to you.
"""
