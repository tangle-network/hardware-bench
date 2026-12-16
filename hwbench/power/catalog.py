"""Generic parts catalog for the DC-DC family.

Parts are generic: core shapes follow the standard EFD/PQ/RM/ER families' published geometry
(rounded), ferrite materials are described by Steinmetz fits typical of MnZn power ferrites,
and semiconductors/capacitors are representative of public datasheets without naming a vendor part.
Each instance exposes a seeded subset of this catalog to the agent.
"""
from __future__ import annotations

# Ferrite materials. Steinmetz: Pv [W/m^3] = k * f[Hz]^alpha * Bpk[T]^beta, at 100 C.
MATERIALS = {
    "MnZn-P": {"mu_r": 2300, "bsat_100c_t": 0.39, "k": 3.2, "alpha": 1.40, "beta": 2.50,
               "note": "general power ferrite, 25 kHz - 500 kHz"},
    "MnZn-H": {"mu_r": 1400, "bsat_100c_t": 0.36, "k": 0.90, "alpha": 1.50, "beta": 2.65,
               "note": "high-frequency power ferrite, 300 kHz - 2 MHz"},
}

# Core sets (pair of halves). ae: effective area mm^2, le: path length mm, ve: volume mm^3,
# aw: winding window mm^2, hw: window (winding) height mm, mlt: mean length per turn mm,
# footprint: board area mm^2, height mm, cost USD per set incl. bobbin.
CORES = {
    "ER9.5":   {"ae": 8.5,  "le": 14.2, "ve": 120,  "aw": 4.5,  "hw": 3.2,  "mlt": 18.5, "footprint": 100,  "height": 5.0,  "cost": 0.35},
    "ER11.5":  {"ae": 11.0, "le": 15.6, "ve": 172,  "aw": 6.6,  "hw": 3.7,  "mlt": 22.0, "footprint": 140,  "height": 6.0,  "cost": 0.40},
    "ER14.5":  {"ae": 17.6, "le": 19.0, "ve": 333,  "aw": 9.7,  "hw": 4.6,  "mlt": 29.0, "footprint": 210,  "height": 6.4,  "cost": 0.45},
    "EFD15":   {"ae": 15.0, "le": 34.0, "ve": 510,  "aw": 11.3, "hw": 11.0, "mlt": 27.0, "footprint": 250,  "height": 8.0,  "cost": 0.50},
    "RM5":     {"ae": 23.8, "le": 22.1, "ve": 526,  "aw": 11.5, "hw": 6.4,  "mlt": 25.0, "footprint": 220,  "height": 10.4, "cost": 0.60},
    "ER18":    {"ae": 30.2, "le": 22.1, "ve": 667,  "aw": 15.0, "hw": 6.2,  "mlt": 36.0, "footprint": 330,  "height": 10.0, "cost": 0.55},
    "EFD20":   {"ae": 31.0, "le": 47.0, "ve": 1460, "aw": 21.5, "hw": 15.4, "mlt": 38.0, "footprint": 400,  "height": 10.0, "cost": 0.70},
    "RM6":     {"ae": 37.0, "le": 28.6, "ve": 1090, "aw": 15.6, "hw": 8.2,  "mlt": 30.0, "footprint": 300,  "height": 12.4, "cost": 0.75},
    "PQ20/16": {"ae": 62.0, "le": 37.6, "ve": 2310, "aw": 28.0, "hw": 10.3, "mlt": 44.0, "footprint": 480,  "height": 16.2, "cost": 0.95},
    "RM8":     {"ae": 64.0, "le": 38.0, "ve": 2430, "aw": 30.0, "hw": 11.0, "mlt": 42.0, "footprint": 530,  "height": 16.4, "cost": 1.05},
    "EFD25":   {"ae": 58.0, "le": 57.0, "ve": 3300, "aw": 36.0, "hw": 18.7, "mlt": 46.0, "footprint": 650,  "height": 12.0, "cost": 1.10},
    "PQ26/20": {"ae": 119.0,"le": 45.0, "ve": 5470, "aw": 47.0, "hw": 11.5, "mlt": 56.0, "footprint": 760,  "height": 20.2, "cost": 1.40},
}

# Magnet wire, heavy build. d: bare copper diameter mm, d_ins: insulated outer diameter mm.
WIRES = {
    "AWG18": {"d": 1.024, "d_ins": 1.098},
    "AWG20": {"d": 0.812, "d_ins": 0.879},
    "AWG22": {"d": 0.644, "d_ins": 0.701},
    "AWG24": {"d": 0.511, "d_ins": 0.562},
    "AWG26": {"d": 0.405, "d_ins": 0.452},
    "AWG28": {"d": 0.321, "d_ins": 0.361},
    "AWG30": {"d": 0.255, "d_ins": 0.290},
    "AWG32": {"d": 0.202, "d_ins": 0.234},
    "AWG36": {"d": 0.127, "d_ins": 0.152},
    "AWG40": {"d": 0.079, "d_ins": 0.099},
}

# N-channel MOSFETs. rds_on at Vgs=5 V, 25 C (ohm); qg total gate charge at 5 V (C); qgd, qgs (C);
# vpl Miller plateau (V); coss (F) at half rating; qrr body-diode reverse recovery charge (C);
# vf body diode forward drop (V); rth_ja junction-ambient (C/W) on the reference 2-layer board;
# rg internal gate resistance (ohm).
MOSFETS = {
    "NM20-A": {"vds": 20, "rds_on": 0.0062, "qg": 9.0e-9,  "qgd": 2.0e-9, "qgs": 2.6e-9, "vpl": 2.4, "coss": 450e-12,  "qrr": 6e-9,   "vf": 0.75, "rth_ja": 60, "rg": 1.0, "footprint": 10.9, "cost": 0.22},
    "NM20-B": {"vds": 20, "rds_on": 0.0028, "qg": 21e-9,   "qgd": 4.2e-9, "qgs": 5.5e-9, "vpl": 2.3, "coss": 950e-12,  "qrr": 12e-9,  "vf": 0.72, "rth_ja": 45, "rg": 1.2, "footprint": 10.9, "cost": 0.38},
    "NM30-A": {"vds": 30, "rds_on": 0.0095, "qg": 7.5e-9,  "qgd": 1.6e-9, "qgs": 2.2e-9, "vpl": 2.6, "coss": 330e-12,  "qrr": 8e-9,   "vf": 0.78, "rth_ja": 60, "rg": 0.9, "footprint": 10.9, "cost": 0.20},
    "NM30-B": {"vds": 30, "rds_on": 0.0042, "qg": 17e-9,   "qgd": 3.6e-9, "qgs": 4.8e-9, "vpl": 2.5, "coss": 720e-12,  "qrr": 15e-9,  "vf": 0.75, "rth_ja": 45, "rg": 1.1, "footprint": 10.9, "cost": 0.34},
    "NM30-C": {"vds": 30, "rds_on": 0.0019, "qg": 38e-9,   "qgd": 7.5e-9, "qgs": 10e-9,  "vpl": 2.4, "coss": 1500e-12, "qrr": 28e-9,  "vf": 0.72, "rth_ja": 35, "rg": 1.4, "footprint": 30.0, "cost": 0.62},
    "NM40-A": {"vds": 40, "rds_on": 0.0130, "qg": 6.8e-9,  "qgd": 1.5e-9, "qgs": 2.0e-9, "vpl": 2.8, "coss": 260e-12,  "qrr": 10e-9,  "vf": 0.80, "rth_ja": 60, "rg": 0.9, "footprint": 10.9, "cost": 0.24},
    "NM40-B": {"vds": 40, "rds_on": 0.0058, "qg": 16e-9,   "qgd": 3.8e-9, "qgs": 4.4e-9, "vpl": 2.7, "coss": 600e-12,  "qrr": 20e-9,  "vf": 0.78, "rth_ja": 45, "rg": 1.1, "footprint": 10.9, "cost": 0.40},
    "NM40-C": {"vds": 40, "rds_on": 0.0026, "qg": 36e-9,   "qgd": 8.0e-9, "qgs": 9.6e-9, "vpl": 2.6, "coss": 1300e-12, "qrr": 38e-9,  "vf": 0.75, "rth_ja": 35, "rg": 1.4, "footprint": 30.0, "cost": 0.70},
    "NM60-A": {"vds": 60, "rds_on": 0.0190, "qg": 7.0e-9,  "qgd": 1.8e-9, "qgs": 2.1e-9, "vpl": 3.0, "coss": 220e-12,  "qrr": 16e-9,  "vf": 0.82, "rth_ja": 60, "rg": 1.0, "footprint": 10.9, "cost": 0.30},
    "NM60-B": {"vds": 60, "rds_on": 0.0080, "qg": 17e-9,   "qgd": 4.5e-9, "qgs": 4.8e-9, "vpl": 2.9, "coss": 520e-12,  "qrr": 32e-9,  "vf": 0.80, "rth_ja": 45, "rg": 1.2, "footprint": 10.9, "cost": 0.52},
    "NM60-C": {"vds": 60, "rds_on": 0.0036, "qg": 40e-9,   "qgd": 9.5e-9, "qgs": 11e-9,  "vpl": 2.8, "coss": 1150e-12, "qrr": 60e-9,  "vf": 0.78, "rth_ja": 35, "rg": 1.5, "footprint": 30.0, "cost": 0.85},
}

# Capacitors. c: nominal capacitance (F); v: rated voltage; esr (ohm) and esl (H) at fsw;
# irms: ripple-current rating (A rms); bias: fraction of capacitance lost at rated voltage
# (MLCC DC-bias derating, applied linearly: Ceff = c * (1 - bias * Vdc / v)); polymer has none.
CAPS = {
    "MLCC-10u-6V3-0603":  {"kind": "mlcc",    "c": 10e-6,  "v": 6.3, "esr": 0.006, "esl": 0.45e-9, "irms": 2.0, "bias": 0.70, "footprint": 1.3,  "cost": 0.03},
    "MLCC-22u-6V3-0805":  {"kind": "mlcc",    "c": 22e-6,  "v": 6.3, "esr": 0.004, "esl": 0.50e-9, "irms": 3.0, "bias": 0.65, "footprint": 2.5,  "cost": 0.05},
    "MLCC-47u-6V3-1206":  {"kind": "mlcc",    "c": 47e-6,  "v": 6.3, "esr": 0.003, "esl": 0.70e-9, "irms": 4.0, "bias": 0.60, "footprint": 5.1,  "cost": 0.09},
    "MLCC-100u-6V3-1210": {"kind": "mlcc",    "c": 100e-6, "v": 6.3, "esr": 0.002, "esl": 0.90e-9, "irms": 5.0, "bias": 0.55, "footprint": 8.0,  "cost": 0.18},
    "MLCC-10u-16V-0805":  {"kind": "mlcc",    "c": 10e-6,  "v": 16,  "esr": 0.005, "esl": 0.50e-9, "irms": 2.5, "bias": 0.60, "footprint": 2.5,  "cost": 0.05},
    "MLCC-22u-16V-1206":  {"kind": "mlcc",    "c": 22e-6,  "v": 16,  "esr": 0.004, "esl": 0.70e-9, "irms": 3.5, "bias": 0.55, "footprint": 5.1,  "cost": 0.10},
    "MLCC-10u-25V-1206":  {"kind": "mlcc",    "c": 10e-6,  "v": 25,  "esr": 0.005, "esl": 0.70e-9, "irms": 3.0, "bias": 0.55, "footprint": 5.1,  "cost": 0.09},
    "MLCC-22u-25V-1210":  {"kind": "mlcc",    "c": 22e-6,  "v": 25,  "esr": 0.004, "esl": 0.90e-9, "irms": 4.0, "bias": 0.50, "footprint": 8.0,  "cost": 0.16},
    "MLCC-4u7-50V-1206":  {"kind": "mlcc",    "c": 4.7e-6, "v": 50,  "esr": 0.008, "esl": 0.70e-9, "irms": 2.5, "bias": 0.55, "footprint": 5.1,  "cost": 0.10},
    "MLCC-10u-50V-1210":  {"kind": "mlcc",    "c": 10e-6,  "v": 50,  "esr": 0.006, "esl": 0.90e-9, "irms": 3.2, "bias": 0.50, "footprint": 8.0,  "cost": 0.20},
    "POLY-100u-6V3":      {"kind": "polymer", "c": 100e-6, "v": 6.3, "esr": 0.012, "esl": 1.8e-9,  "irms": 3.0, "bias": 0.0,  "footprint": 12.0, "cost": 0.30},
    "POLY-330u-6V3":      {"kind": "polymer", "c": 330e-6, "v": 6.3, "esr": 0.009, "esl": 2.2e-9,  "irms": 4.2, "bias": 0.0,  "footprint": 27.0, "cost": 0.45},
    "POLY-150u-16V":      {"kind": "polymer", "c": 150e-6, "v": 16,  "esr": 0.018, "esl": 2.2e-9,  "irms": 3.0, "bias": 0.0,  "footprint": 27.0, "cost": 0.50},
    "POLY-47u-35V":       {"kind": "polymer", "c": 47e-6,  "v": 35,  "esr": 0.030, "esl": 2.5e-9,  "irms": 2.4, "bias": 0.0,  "footprint": 40.0, "cost": 0.60},
}

ALL = {"cores": CORES, "materials": MATERIALS, "wires": WIRES, "mosfets": MOSFETS, "caps": CAPS}
