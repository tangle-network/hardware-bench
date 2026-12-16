"""Run the DC-DC netlists in ngspice and reduce waveforms to measured quantities."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from ..common import SolverError, run
from . import netlist

NGSPICE_TIMEOUT_S = 240


def read_wrdata(path: Path) -> dict[str, np.ndarray]:
    lines = Path(path).read_text().splitlines()
    if len(lines) < 3:
        raise SolverError(f"{path.name}: solver wrote no data")
    names = [n.lower() for n in lines[0].split()]
    data = np.loadtxt(lines[1:], ndmin=2)
    if data.shape[1] == len(names):
        return {n: data[:, i] for i, n in enumerate(names)}
    if data.shape[1] == 2 * len(names):  # complex vectors written as re, im pairs
        return {n: data[:, 2 * i] for i, n in enumerate(names)}
    raise SolverError(f"{path.name}: {data.shape[1]} columns for {len(names)} vectors")


def _ngspice(text: str, work: Path, tag: str) -> dict[str, np.ndarray]:
    work.mkdir(parents=True, exist_ok=True)
    cir = work / f"{tag}.cir"
    out = work / f"{tag}.dat"
    cir.write_text(text.replace("__OUT__", str(out)))
    proc = run(["ngspice", "-b", cir.name], cwd=work, timeout=NGSPICE_TIMEOUT_S, log=work / f"{tag}.log")
    if not out.exists():
        tail = (proc.stdout + proc.stderr)[-1500:]
        raise SolverError(f"ngspice produced no {tag} waveform (exit {proc.returncode}): {tail}")
    try:
        return read_wrdata(out)
    finally:
        out.unlink(missing_ok=True)  # read once; a seed runs dozens of transients and filled a box disk


def timeline(spec: dict) -> dict:
    t_ss = spec["controller"]["t_ss"]
    t1 = t_ss + 0.5e-3
    t2 = t1 + 0.6e-3
    return {"t_ss": t_ss, "t1": t1, "t2": t2, "tend": t2 + 0.4e-3, "win": 0.2e-3, "settle_win": 0.35e-3}


def transient(spec: dict, d: dict, vin: float, work: Path, tag: str) -> dict:
    t = timeline(spec)
    w = _ngspice(netlist.switching(spec, d, vin, t, "__OUT__"), work, tag)
    time = w["time"]
    vout, il = w["v(out)"], w["i(vmil)"]
    per = 1.0 / d["fsw"]

    def at(name, tt):
        return float(np.interp(tt, time, w[name]))

    def avg(name, a, b):
        return (at(name, b) - at(name, a)) / (b - a)

    def mask(a, b):
        return (time >= a) & (time <= b)

    wf_a, wf_b = t["t2"] - t["win"], t["t2"]          # full-load steady window
    wh_a, wh_b = t["t1"] - t["win"], t["t1"]          # half-load steady window
    full = mask(wf_a, wf_b)
    vnom = spec["vout"]

    # cycle-averaged output for settling (moving average over one switching period)
    dt = time[1] - time[0]
    k = max(1, int(round(per / dt)))
    # trailing one-period average: vavg[i] = mean(vout over (time[i] - T, time[i]]); valid from index k-1
    vavg = np.full_like(vout, np.nan)
    vavg[k - 1:] = np.convolve(vout, np.ones(k) / k, mode="valid")

    def settle(t0, t_end):
        sel = mask(t0, t_end)
        final = float(np.mean(vout[mask(t_end - 0.05e-3, t_end)]))
        band = spec["settle_band"] * vnom
        bad = np.where(sel & ~(np.abs(vavg - final) <= band))[0]
        return (float(time[bad[-1]]) - t0) if bad.size else 0.0

    p_in = avg("v(ein)", wf_a, wf_b)
    p_out = avg("v(eout)", wf_a, wf_b)
    il_rms = math.sqrt(max(avg("v(ql2)", wf_a, wf_b), 0.0))
    il_dc = avg("v(qil)", wf_a, wf_b)
    sw_ = t["settle_win"]
    up_sel = mask(t["t1"], t["t1"] + sw_)
    dn_sel = mask(t["t2"], t["t2"] + sw_)
    ss_sel = mask(0, t["t1"])
    return {
        "vin": vin,
        "vout_full": float(np.mean(vout[full])),
        "vout_half": float(np.mean(vout[mask(wh_a, wh_b)])),
        "ripple_pp": float(np.ptp(vout[full])),
        "undershoot": float(np.mean(vout[mask(wh_a, wh_b)]) - np.min(vout[up_sel])),
        "overshoot": float(np.max(vout[dn_sel]) - np.mean(vout[full])),
        "settle_up": settle(t["t1"], t["t1"] + sw_),
        "settle_down": settle(t["t2"], t["t2"] + sw_),
        "startup_overshoot": float(np.max(vout[ss_sel]) - vnom),
        "il_peak": float(np.max(np.abs(il))),
        "il_max_full": float(np.max(il[full])),
        "il_min_full": float(np.min(il[full])),
        "il_rms": il_rms,
        "il_dc": il_dc,
        "il_ripple_rms": math.sqrt(max(il_rms ** 2 - il_dc ** 2, 0.0)),
        "p_in_sim": p_in,
        "p_out": p_out,
        "p_hs_sim": avg("v(ephs)", wf_a, wf_b),
        "p_ls_sim": avg("v(epls)", wf_a, wf_b),
        "icout_rms": math.sqrt(max(avg("v(qco2)", wf_a, wf_b), 0.0)),
        "icin_rms": math.sqrt(max(avg("v(qci2)", wf_a, wf_b), 0.0)),
        "vsw_max": float(np.max(w["v(sw)"])),
        "vsw_min": float(np.min(w["v(sw)"])),
        "vin_ripple_pp": float(np.ptp(w["v(in)"][full])),
        "samples": int(time.size),
    }


def loop_gain(spec: dict, d: dict, vin: float, iload: float, work: Path, tag: str) -> dict:
    w = _ngspice(netlist.loop(spec, d, vin, iload, "__OUT__"), work, tag)
    f = w["frequency"]
    a = w["tr"] + 1j * w["ti"]
    b = w["sr"] + 1j * w["si"]
    with np.errstate(divide="ignore", invalid="ignore"):
        tl = -a / b
    mag = 20 * np.log10(np.abs(tl))
    ph = np.degrees(np.unwrap(np.angle(tl)))
    # reference the unwrapped phase so the lowest frequency lies in (-180, 180]
    ph -= 360 * math.ceil((ph[0] - 180) / 360)
    res = {"vin": vin, "iload": iload, "dc_gain_db": float(mag[0])}
    if not np.all(np.isfinite(mag)) or mag[0] <= 0:
        res.update({"fc": None, "pm": None, "gm": None, "stable_structure": False})
        return res
    above = mag > 0
    crossings = np.where(above[:-1] & ~above[1:])[0]
    if crossings.size == 0:
        res.update({"fc": None, "pm": None, "gm": None, "stable_structure": False})
        return res
    i = crossings[-1]
    fr = (0 - mag[i]) / (mag[i + 1] - mag[i])
    fc = float(10 ** (np.log10(f[i]) + fr * (np.log10(f[i + 1]) - np.log10(f[i]))))
    pc = float(ph[i] + fr * (ph[i + 1] - ph[i]))
    # the phase must stay above -180 wherever the loop gain exceeds unity (no conditional stability)
    worst_ph_above = float(np.min(ph[: i + 1]))
    pm = min(180 + pc, 180 + worst_ph_above)
    gm = 99.0
    beyond = np.where((ph[:-1] > -180) & (ph[1:] <= -180))[0]
    beyond = beyond[beyond >= i]
    if beyond.size:
        j = beyond[0]
        fr2 = (-180 - ph[j]) / (ph[j + 1] - ph[j])
        gm = float(-(mag[j] + fr2 * (mag[j + 1] - mag[j])))
    res.update({"fc": fc, "pm": float(pm), "gm": gm, "stable_structure": True})
    return res
