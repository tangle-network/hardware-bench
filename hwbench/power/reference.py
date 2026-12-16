"""Reference designer for the DC-DC family: a textbook synchronous-buck procedure (ripple-ratio
inductor sizing, area-limited core and winding selection, capacitor sizing for ripple and load step,
Type-III compensation tuned on an analytic averaged loop model). The generator then grades the
reference with the full grader; specs are derived from what the grader measured."""
from __future__ import annotations

import math
import random

import numpy as np

from . import catalog, model

MU0 = model.MU0


def _ceil(x):
    return int(math.ceil(x - 1e-9))


def design_inductor(spec, fsw, ripple_ratio, rng):
    vout, iout, vin_max = spec["vout"], spec["iout"], spec["vin_max"]
    l_target = vout * (1 - vout / vin_max) / (ripple_ratio * iout * fsw)
    dI = vout * (1 - vout / vin_max) / (l_target * fsw)
    i_pk = 1.2 * (iout + dI / 2)
    i_rms = math.sqrt(iout ** 2 + dI ** 2 / 12)
    best = None
    cores = sorted(spec["parts"]["cores"].items(), key=lambda kv: kv[1]["footprint"])
    for cid, core in cores:
        if core["height"] > spec["height_max"]:
            continue
        mat = catalog.MATERIALS[core["material"]]
        ae = core["ae"] * 1e-6
        n_min = _ceil(l_target * i_pk / (0.70 * mat["bsat_100c_t"] * ae))
        for n in range(max(n_min, 2), n_min + 6):
            # solve gap for L (fixed-point on fringing factor)
            lg = 1e-4
            for _ in range(30):
                f = 1 + (lg / math.sqrt(ae)) * math.log(2 * core["hw"] * 1e-3 / lg)
                lg_new = MU0 * n * n * ae * f / l_target - core["le"] * 1e-3 / mat["mu_r"]
                if lg_new <= 2e-5:
                    break
                lg = 0.5 * lg + 0.5 * lg_new
            if lg_new <= 2e-5 or lg * 1e3 > model.GAP_MAX_MM:
                continue
            gap_mm = round(lg * 1e3, 3)
            for wid, wire in sorted(spec["parts"]["wires"].items(), key=lambda kv: -kv[1]["d"]):
                a1 = math.pi * (wire["d"] / 2) ** 2  # mm^2
                strands = max(1, _ceil(i_rms / 6.0 / a1))
                if strands > 40:
                    continue
                cand = {"core": cid, "turns": n, "gap_mm": gap_mm, "wire": wid, "strands": strands}
                ind = model.inductor({"inductor": cand}, spec["parts"])
                if ind["fill"] > 0.34:
                    continue
                p_core = model.core_loss(ind, fsw, dI)
                p_cu = model.copper_loss(ind, iout, dI / math.sqrt(12), fsw)
                dt = (p_core + p_cu) * model.inductor_rth(ind)
                if dt > 0.75 * spec["dt_ind_max"]:
                    continue
                score = p_core + p_cu + 0.004 * core["footprint"]  # loss vs area trade
                if best is None or score < best[0]:
                    best = (score, cand, ind)
                break
    return best


def pick_fets(spec, fsw):
    vin, vout, iout = spec["vin_nom"], spec["vout"], spec["iout"]
    duty = vout / vin
    rated = {k: v for k, v in spec["parts"]["mosfets"].items() if v["vds"] >= spec["v_derate"] * spec["vin_max"] * 1.05}
    best = None
    for hk, h in rated.items():
        for lk, l in rated.items():
            p_hs = iout ** 2 * duty * h["rds_on"] * spec["rds_hot_factor"] + model.mosfet_switching_loss(
                h, vin, iout, iout, fsw, spec["driver"]["vdrv"], spec["driver"]["rdrv"]) + h["qg"] * vin * fsw
            p_ls = iout ** 2 * (1 - duty) * l["rds_on"] * spec["rds_hot_factor"] + l["qrr"] * vin * fsw + l["qg"] * vin * fsw
            p = p_hs + p_ls + 0.5 * (h["coss"] + l["coss"]) * vin ** 2 * fsw + 0.01 * (h["footprint"] + l["footprint"])
            if spec["ta"] + 1.3 * p_hs * h["rth_ja"] > spec["tj_max"] - 10 or spec["ta"] + 1.3 * p_ls * l["rth_ja"] > spec["tj_max"] - 10:
                continue
            if best is None or p < best[0]:
                best = (p, hk, lk)
    return best


def pick_caps(spec, v_dc, c_needed, i_rms, esr_max=None):
    best = None
    for pid, p in spec["parts"]["caps"].items():
        if p["v"] < spec["v_derate"] * v_dc:
            continue
        ceff = p["c"] * max(0.05, 1 - p["bias"] * v_dc / p["v"])
        n = max(_ceil(c_needed / ceff), _ceil(1.3 * i_rms / p["irms"]), 1)
        if esr_max is not None:
            n = max(n, _ceil(p["esr"] / esr_max))
        if n > 40:
            continue
        fp = n * p["footprint"]
        if best is None or fp < best[0]:
            best = (fp, [{"part": pid, "count": n}])
    return best[1] if best else None


def analytic_loop(spec, d, comp, vin, iload, f):
    """Loop gain T(f) for the op-amp-style compensator and averaged buck (mirrors netlist.loop)."""
    ctl = spec["controller"]
    s = 2j * math.pi * f
    a0, gbw = ctl["ea_a0"], ctl["ea_gbw"]
    A = a0 / (1 + s * a0 / (2 * math.pi * gbw))
    R1, R2, R3, C1, C2, C3, Rb = (comp[k] for k in ("R1", "R2", "R3", "C1", "C2", "C3", "Rb"))
    Yin = 1 / R1 + 1 / (R3 + 1 / (s * C3))
    Yf = s * C2 + 1 / (R2 + 1 / (s * C1))
    Ysum = Yin + Yf + 1 / Rb
    Gc = -A * Yin / (Ysum + A * Yf)
    duty = min(max(spec["vout"] / vin, 0.02), 0.98)
    rser = (duty * d["hs"]["rds_on"] + (1 - duty) * d["ls"]["rds_on"]) * spec["rds_hot_factor"] + d["ind"]["Rdc"]
    zc = d["cout"]["ESR"] + s * d["cout"]["ESL"] + 1 / (s * d["cout"]["C"])
    zo = 1 / (1 / zc + iload / spec["vout"])
    gvd = vin / ctl["ramp_pp"] * zo / (zo + rser + s * d["ind"]["L"])
    return -Gc * gvd


def loop_metrics(T, f):
    mag = 20 * np.log10(np.abs(T))
    ph = np.degrees(np.unwrap(np.angle(T)))
    ph -= 360 * math.ceil((ph[0] - 180) / 360)
    above = mag > 0
    cr = np.where(above[:-1] & ~above[1:])[0]
    if mag[0] <= 0 or cr.size == 0:
        return None
    i = cr[-1]
    fc = f[i]
    pm = 180 + min(ph[: i + 1].min(), ph[i])
    gm = 99.0
    b = np.where((ph[:-1] > -180) & (ph[1:] <= -180))[0]
    b = b[b >= i]
    if b.size:
        gm = -mag[b[0]]
    return fc, pm, gm


def design_comp(spec, d, rng):
    ctl = spec["controller"]
    fsw = d["fsw"]
    L, C, esr = d["ind"]["L"], d["cout"]["C"], d["cout"]["ESR"]
    f_lc = 1 / (2 * math.pi * math.sqrt(L * C))
    f_esr = 1 / (2 * math.pi * esr * C)
    f = np.logspace(1, math.log10(fsw), 400)
    R1 = 10e3
    Rb = R1 * ctl["vref"] / (spec["vout"] - ctl["vref"])
    best = None
    for fc_div in (8, 10, 12, 15, 20):
        fc = fsw / fc_div
        if fc < 2.5 * f_lc:
            continue
        for kz1 in (0.5, 0.7, 1.0):
            for kz2 in (0.8, 1.0, 1.4):
                for kp in (0.5, 1.0):
                    fz1, fz2 = kz1 * f_lc, kz2 * f_lc
                    fp2 = min(f_esr, kp * fsw / 2)
                    fp3 = kp * fsw / 2
                    C3 = 1 / (2 * math.pi * R1 * fz2)
                    R3 = 1 / (2 * math.pi * fp2 * C3)
                    if R3 >= R1:
                        continue

                    def comp_for(R2):
                        C1 = 1 / (2 * math.pi * R2 * fz1)
                        C2 = 1 / (2 * math.pi * R2 * fp3)
                        return {"R1": R1, "R2": R2, "R3": R3, "C1": C1, "C2": C2, "C3": C3, "Rb": Rb}

                    lo, hi = 10.0, 5e6
                    for _ in range(50):  # bisection on |T(fc)| = 1 at nominal line, full load
                        mid = math.sqrt(lo * hi)
                        t = abs(analytic_loop(spec, d, comp_for(mid), spec["vin_nom"], spec["iout"], np.array([fc]))[0])
                        lo, hi = (mid, hi) if t < 1 else (lo, mid)
                    comp = comp_for(math.sqrt(lo * hi))
                    if not (1e-12 <= comp["C2"] and comp["C1"] <= 10e-6 and comp["C3"] <= 10e-6 and comp["R2"] <= 1e8):
                        continue
                    worst_pm, worst_gm, worst_fc = 999, 999, 0
                    ok = True
                    for vin in (spec["vin_min"], spec["vin_max"]):
                        for il in (spec["iout"], 0.1 * spec["iout"]):
                            m = loop_metrics(analytic_loop(spec, d, comp, vin, il, f), f)
                            if m is None:
                                ok = False
                                break
                            worst_fc, worst_pm, worst_gm = max(worst_fc, m[0]), min(worst_pm, m[1]), min(worst_gm, m[2])
                    if not ok or worst_fc > 0.18 * fsw or worst_gm < 10:
                        continue
                    score = worst_pm + 0.5 * (fc / fsw * 100)
                    if worst_pm >= 50 and (best is None or score > best[0]):
                        best = (score, comp, {"fc": fc, "pm": worst_pm, "gm": worst_gm})
    return best


def comp_netlist(c) -> str:
    return (f"* Type III: R1||(R3+C3) from vout to fb; C2||(R2+C1) from fb to comp; Rb from fb to ground\n"
            f"R1 vout fb {c['R1']:.5g}\nR3 vout n3 {c['R3']:.5g}\nC3 n3 fb {c['C3']:.5g}\n"
            f"R2 fb n2 {c['R2']:.5g}\nC1 n2 comp {c['C1']:.5g}\nC2 fb comp {c['C2']:.5g}\nRb fb 0 {c['Rb']:.5g}\n")


def design(spec: dict, rng: random.Random):
    """Return (design_json, compensator_text) or None if this spec has no reference in reach."""
    fsws = [f for f in (250e3, 350e3, 500e3, 700e3, 1.0e6) if spec["fsw_min"] <= f <= spec["fsw_max"]]
    rng.shuffle(fsws)
    for fsw in fsws:
        for r in (0.3, 0.4, 0.25):
            bi = design_inductor(spec, fsw, r, rng)
            if bi is None:
                continue
            _, ind_json, ind = bi
            fets = pick_fets(spec, fsw)
            if fets is None:
                continue
            _, hk, lk = fets
            dI = spec["vout"] * (1 - spec["vout"] / spec["vin_max"]) / (ind["L"] * fsw)
            dev_target = spec["dev_target_frac"] * spec["vout"]
            fc_guess = fsw / 10
            c_step = 0.5 * spec["iout"] / (2 * math.pi * fc_guess * dev_target)
            c_rip = dI / (8 * fsw * spec["ripple_target_frac"] * spec["vout"])
            outc = pick_caps(spec, spec["vout"], max(c_step, c_rip), dI / math.sqrt(12),
                             esr_max=0.5 * spec["ripple_target_frac"] * spec["vout"] / dI)
            duty = spec["vout"] / spec["vin_min"]
            i_in = spec["iout"] * math.sqrt(duty * (1 - duty))
            c_in = spec["iout"] * duty * (1 - duty) / (fsw * 0.01 * spec["vin_nom"])
            inc = pick_caps(spec, spec["vin_max"], c_in, i_in)
            if not outc or not inc:
                continue
            dj = {"fsw_hz": fsw, "inductor": ind_json, "high_side": hk, "low_side": lk,
                  "output_caps": outc, "input_caps": inc}
            d = {"fsw": fsw, "ind": ind, "hs": spec["parts"]["mosfets"][hk], "ls": spec["parts"]["mosfets"][lk],
                 "cout": model.cap_bank(outc, spec["parts"], spec["vout"], "o"),
                 "cin": model.cap_bank(inc, spec["parts"], spec["vin_max"], "i")}
            bc = design_comp(spec, d, rng)
            if bc is None:
                continue
            return dj, comp_netlist(bc[1]), bc[2]
    return None
