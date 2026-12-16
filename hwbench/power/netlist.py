"""ngspice netlists the DC-DC grader builds from a submitted design.

switching(): cycle-by-cycle transient of the synchronous buck with the fixed voltage-mode controller
(error amplifier, sawtooth PWM, fixed dead time, soft start), the agent's power stage and
compensation network, a resistive half load and an electronic-load step to full load and back.
Energies and squared currents are integrated inside ngspice at solver resolution.

loop(): small-signal loop gain from the state-space-averaged model at one line/load point, broken
with a series voltage injection at the output sense node (Middlebrook).
"""
from __future__ import annotations

import math


def _compnet(elems) -> str:
    lines = [".subckt compnet vout fb comp"]
    for name, n1, n2, v in elems:
        lines.append(f"{name} {n1} {n2} {v:.6g}")
    lines.append(".ends compnet")
    return "\n".join(lines)


def controller_lib(spec: dict) -> str:
    """The fixed controller IC model, published to the agent verbatim as kit/controller.lib.
    hwb_ea:    error amplifier with soft-started reference (transient use)
    hwb_ea_dc: same amplifier with a DC reference (small-signal use)
    hwb_pwm:   sawtooth PWM comparator, fixed dead time, ideal 5 V gate drivers (ghs is referenced to sw)"""
    ctl = spec["controller"]
    gm = ctl["ea_gm"]
    r = ctl["ea_a0"] / gm
    c = gm / (2 * math.pi * ctl["ea_gbw"])
    vhi = ctl["ramp_valley"] + ctl["dmax"] * ctl["ramp_pp"]
    vlo = ctl["comp_min"]
    ea_body = f"""Gea 0 ea vref fb {gm:.6g}
Rea ea 0 {r:.6g}
Cea ea 0 {c:.6g}
Dclh ea clh DCLAMP
Vclh clh 0 {vhi + 0.05:.6g}
Dcll cll ea DCLAMP
Vcll cll 0 {vlo - 0.05:.6g}
Bcomp comp 0 V = min(max(v(ea), {vlo:.6g}), {vhi:.6g})"""
    tau = ctl["t_dead"] / math.log(2)
    vv, vpp = ctl["ramp_valley"], ctl["ramp_pp"]
    return f"""* hwbench controller IC model (voltage mode). Parameters for this task:
*   Vref={ctl['vref']:g} V (soft start 0 -> Vref linearly over {ctl['t_ss'] * 1e3:g} ms from t=0)
*   error amp: transconductance {gm:g} S into {r:.4g} ohm || {c:.4g} F (A0={ctl['ea_a0']:g}, GBW={ctl['ea_gbw']:g} Hz),
*              voltage output COMP clamped to [{vlo:g}, {vhi:g}] V
*   PWM: sawtooth valley {vv:g} V, amplitude {vpp:g} V at FSW (parameter), max duty {ctl['dmax']:g},
*        dead time {ctl['t_dead'] * 1e9:g} ns on both edges, ideal 5 V gate drive
.model DCLAMP D(Is=1e-14 N=0.2)
.subckt hwb_ea fb comp
Vref vref 0 PWL(0 0 {ctl['t_ss']:.6g} {ctl['vref']:.6g})
{ea_body}
.ends hwb_ea
.subckt hwb_ea_dc fb comp
Vref vref 0 DC {ctl['vref']:.6g}
{ea_body}
.ends hwb_ea_dc
.subckt hwb_pwm comp sw ghs gls params: FSW=500k
Vramp ramp 0 PULSE({vv:.6g} {vv + vpp:.6g} 0 {{1/FSW - 5e-9}} 5e-9 0 {{1/FSW}})
Bpwm pwm 0 V = u(v(comp) - v(ramp))
Rdl pwm pwmd 1k
Cdl pwmd 0 {tau / 1e3:.6g}
Bhs ghs sw V = 5 * u(v(pwm) - 0.5) * u(v(pwmd) - 0.5)
Bls gls 0 V = 5 * u(0.5 - v(pwm)) * u(0.5 - v(pwmd))
.ends hwb_pwm
"""


def switching(spec: dict, d: dict, vin: float, t: dict, out_file: str) -> str:
    fsw = d["fsw"]
    per = 1.0 / fsw
    ind, cout, cin = d["ind"], d["cout"], d["cin"]
    hs, ls = d["hs"], d["ls"]
    ron_hs, ron_ls = hs["rds_on"] * spec["rds_hot_factor"], ls["rds_on"] * spec["rds_hot_factor"]
    vout, iout = spec["vout"], spec["iout"]
    r_half = vout / (0.5 * iout)
    tr = 0.5 * iout / spec["step_slew_a_per_s"]
    tstep = per / 100
    maxstep = per / 200
    return f"""* hwbench dcdc switching transient vin={vin:g}
.option method=gear reltol=1e-3 abstol=1e-9 vntol=1e-6 itl4=100 interp
Vsrc vsrc 0 DC {vin:.6g}
Lsrc vsrc ls1 {spec['source_l']:.6g}
Rsrc ls1 in {spec['source_r']:.6g}
* input capacitor bank (DC-bias derated C, ESR, ESL)
Vmci in ci0 0
Lci ci0 ci1 {cin['ESL']:.6g}
Rci ci1 ci2 {cin['ESR']:.6g}
Cci ci2 0 {cin['C']:.6g} IC={vin:.6g}
* power stage: ideal switches with hot Rds(on), body diodes
Vmhs in hsd 0
Shs hsd sw ghs sw SWM_HS
.model SWM_HS SW(Ron={ron_hs:.6g} Roff=1e6 Vt=2.5 Vh=0)
Dhs sw hsd DBODY_HS
.model DBODY_HS D(Is={_diode_is(hs, iout):.4g} N=1 Rs=0.005)
Vmls sw lsd 0
Sls lsd 0 gls 0 SWM_LS
.model SWM_LS SW(Ron={ron_ls:.6g} Roff=1e6 Vt=2.5 Vh=0)
Dls 0 lsd DBODY_LS
.model DBODY_LS D(Is={_diode_is(ls, iout):.4g} N=1 Rs=0.005)
* wound inductor: L from core/turns/gap, winding DC resistance at 100 C
Vmil sw lx0 0
Lmain lx0 lx1 {ind['L']:.6g} IC=0
Rdcr lx1 out {ind['Rdc']:.6g}
* output capacitor bank
Vmco out co0 0
Lco co0 co1 {cout['ESL']:.6g}
Rco co1 co2 {cout['ESR']:.6g}
Cco co2 0 {cout['C']:.6g} IC=0
* load: resistor at half load, electronic load steps to full load at t1 and back at t2
Vmld out ld0 0
Rhalf ld0 0 {r_half:.6g}
Iload ld0 0 PWL(0 0 {t['t1']:.6g} 0 {t['t1'] + tr:.6g} {0.5 * iout:.6g} {t['t2']:.6g} {0.5 * iout:.6g} {t['t2'] + tr:.6g} 0)
{controller_lib(spec)}
Xea fb comp hwb_ea
Xpwm comp sw ghs gls hwb_pwm FSW={fsw:.6g}
* feedback / compensation network (agent)
Xcomp out fb comp compnet
{_compnet(d['comp'])}
* energy and charge integrators (1 F caps): E = integral of power, Q2 = integral of i^2
Bein 0 ein I = v(vsrc) * (-i(Vsrc))
Cein ein 0 1 IC=0
Beout 0 eout I = v(out) * i(Vmld)
Ceout eout 0 1 IC=0
Bphs 0 ephs I = (v(in) - v(sw)) * i(Vmhs)
Cphs ephs 0 1 IC=0
Bpls 0 epls I = v(sw) * i(Vmls)
Cpls epls 0 1 IC=0
Bql 0 ql2 I = i(Vmil) * i(Vmil)
Cql ql2 0 1 IC=0
Bqil 0 qil I = i(Vmil)
Cqil qil 0 1 IC=0
Bqco 0 qco2 I = i(Vmco) * i(Vmco)
Cqco qco2 0 1 IC=0
Bqci 0 qci2 I = i(Vmci) * i(Vmci)
Cqci qci2 0 1 IC=0
.tran {tstep:.6g} {t['tend']:.6g} 0 {maxstep:.6g} uic
.control
set wr_singlescale
set wr_vecnames
option numdgt=8
run
wrdata {out_file} v(out) i(Vmil) v(in) v(sw) v(comp) v(ein) v(eout) v(ephs) v(epls) v(ql2) v(qil) v(qco2) v(qci2)
quit
.endc
.end
"""


def _diode_is(fet: dict, iout: float) -> float:
    """Saturation current giving the catalog body-diode drop vf at the rated output current (N=1, 100 C)."""
    vt = 0.0321
    return max(iout, 0.5) / math.exp(fet["vf"] / vt)


def loop(spec: dict, d: dict, vin: float, iload: float, out_file: str) -> str:
    ctl = spec["controller"]
    ind, cout = d["ind"], d["cout"]
    duty = min(max(spec["vout"] / vin, 0.02), 0.98)
    r_series = (duty * d["hs"]["rds_on"] + (1 - duty) * d["ls"]["rds_on"]) * spec["rds_hot_factor"] + ind["Rdc"]
    rl = spec["vout"] / iload
    return f"""* hwbench dcdc averaged loop gain vin={vin:g} iload={iload:g}
Vin in 0 DC {vin:.6g}
Bduty dty 0 V = (v(comp) - {ctl['ramp_valley']:.6g}) / {ctl['ramp_pp']:.6g}
Bsw swa 0 V = v(dty) * v(in)
Rser swa lx0 {r_series:.6g}
Lmain lx0 out {ind['L']:.6g}
Lco out co1 {cout['ESL']:.6g}
Rco co1 co2 {cout['ESR']:.6g}
Cco co2 0 {cout['C']:.6g}
Rload out 0 {rl:.6g}
{controller_lib(spec)}
Xea fb comp hwb_ea_dc
Vinj vsense out DC 0 AC 1
Xcomp vsense fb comp compnet
{_compnet(d['comp'])}
.ac dec 60 10 {d['fsw']:.6g}
.control
set wr_singlescale
set wr_vecnames
option numdgt=8
run
let tr = real(v(out))
let ti = imag(v(out))
let sr = real(v(vsense))
let si = imag(v(vsense))
wrdata {out_file} tr ti sr si
quit
.endc
.end
"""
