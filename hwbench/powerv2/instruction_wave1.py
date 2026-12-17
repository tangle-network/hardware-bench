"""Wave-1 DC-DC physics model descriptions, shared verbatim with hwbench/power/instruction.py's formulas."""
from __future__ import annotations


def _si(x, unit, digits=3):
    for scale, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")):
        if abs(x) >= scale or scale == 1e-12:
            return f"{x / scale:.{digits}g} {prefix}{unit}"
    return f"{x:g} {unit}"


def wave1_models(inst: dict) -> str:
    c = inst["controller"]
    return f"""## The controller (fixed)

`/app/kit/controller.lib` is the controller's SPICE model, exactly as the grader uses it. It is a voltage-mode
controller: Vref = {c['vref']:g} V with a {c['t_ss'] * 1e3:g} ms linear soft start; an error amplifier with
A0 = {c['ea_a0']:g}, GBW = {_si(c['ea_gbw'], 'Hz')}, and a voltage output (COMP) clamped to [{c['comp_min']:g} V,
{c['ramp_valley'] + c['dmax'] * c['ramp_pp']:g} V]; a sawtooth PWM with valley {c['ramp_valley']:g} V and
amplitude {c['ramp_pp']:g} V (duty = (COMP - {c['ramp_valley']:g}) / {c['ramp_pp']:g}, max {c['dmax']:g}); a fixed
{c['t_dead'] * 1e9:g} ns dead time on both edges; ideal 5 V gate drive. The non-inverting input is Vref; your network
sets the output voltage and the loop dynamics. The grader instantiates it as
`Xea fb comp hwb_ea` and `Xpwm comp sw ghs gls hwb_pwm FSW=<your fsw>`.

## How the grader evaluates a design

**Switching transient** (ngspice, cycle by cycle). Power stage: the two FETs as ideal switches with the operating
point's Rds(on), each with its body diode (drop = catalog vf at {inst['iout']:g} A); your inductor (L and winding DC
resistance as defined below); the input and output capacitor banks as C (DC-bias derated), ESR and ESL in series.
Load: a resistor drawing 50 % load from t = 0; an electronic load adds the other 50 % at t1 = {(c['t_ss'] + 0.5e-3) * 1e3:g} ms
(slew {inst['step_slew_a_per_s'] / 1e6:g} A/us) and removes it at t2 = t1 + 0.6 ms; the run ends at t2 + 0.4 ms.
Steady-state windows are the 0.2 ms before t1 (half load) and before t2 (full load). Undershoot/overshoot are
measured on the raw output against the preceding steady value; settling uses a one-period trailing average within
the 0.35 ms after each step.

**Loop gain** at Vin_min and Vin_max, each at full load and at 10 % load, from the state-space-averaged buck:
duty-controlled source d x Vin, series resistance D x Rds_hs + (1 - D) x Rds_ls (at the operating point's Tj) +
inductor DCR, D = Vout/Vin, your inductor, the output bank, a resistive load, the `hwb_ea_dc` amplifier and your
network, broken with a series AC voltage source between the output and your network's `vout` port:
T(f) = -V(output)/V(vout port), 10 Hz to fsw. Phase margin is 180 deg + the phase at the last unity-gain crossing,
and the phase must stay above -180 deg at every frequency where |T| > 1. Gain margin is -|T| in dB where the phase
first falls through -180 deg above crossover (99 dB if it never does).

**Inductor** (core: Ae, le, window area Aw, window height hw, mean length per turn MLT; material: mu_r, Bsat, Steinmetz k, alpha, beta):
- L = mu0 N^2 Ae F / (lg + le / mu_r), fringing F = 1 + (lg / sqrt(Ae)) ln(2 hw / lg), lg = gap_mm (total gap)
- B_peak = mu0 N I_peak / (lg + le / mu_r) with I_peak the largest |inductor current| in any transient run
- DC resistance at 100 C: R_dc = 2.30e-8 ohm m x N x MLT / (strands x pi d^2 / 4), d the bare wire diameter
- fill = N x strands x pi d_ins^2 / 4 / Aw
- core loss = k f^alpha B_ac^beta x Ve, B_ac = L dI / (2 N Ae), dI the peak-to-peak ripple at Vin_nom full load (W, SI units)
- copper loss = R_dc (I_dc^2 + F_skin I_ripple_rms^2), F_skin = 1 if d <= 2 delta, else d / (4 delta) + 0.25, delta = 75 um x sqrt(1 MHz / fsw)
- temperature rise = (core + copper loss) x 53 x Ve[cm^3]^-0.54 C/W

**Efficiency** at Vin_nom, full load, nominal tolerances = P_out / (P_in,sim + P_core + P_ac,copper + P_overlap + P_coss + P_qrr + P_gate), where
P_in,sim is the simulated input power (it already contains conduction, dead-time diode, DCR and ESR losses) and
- P_overlap = 0.5 Vin fsw (I_valley t_on + I_peak t_off) for the high-side FET, t = (Qgd + Qgs/2) / Ig,
  Ig,on = (5 V - Vplateau) / ({inst['driver']['rdrv']:g} ohm + Rg), Ig,off = Vplateau / ({inst['driver']['rdrv']:g} ohm + Rg)
- P_coss = 0.5 (Coss_hs + Coss_ls) Vin^2 fsw;  P_qrr = Qrr_ls Vin fsw;  P_gate = (Qg_hs + Qg_ls) Vin fsw (gate drive is fed from Vin)

**Capacitors**: C_eff = C x (1 - bias x Vdc / Vrated) per part (Vdc = Vout for the output bank, Vin_max for the input bank);
bank ripple current is shared among parts in proportion to 1/ESR.
"""
