"""PVT corners, component tolerance model and the electro-thermal fixed point for the v2 power family.

Wave-1 physics (catalog, inductor, Steinmetz core loss, skin effect, switching overlap, capacitor DC bias) is
unchanged. v2 adds:
- Ambient temperature range [ta_min, ta_nom, ta_max]. The fixed wave-1 rds_hot_factor becomes a junction-temperature
  coefficient alpha_rds = (rds_hot_factor - 1) / 75 per C, so Rds(Tj) = Rds_25 * (1 + alpha_rds * (Tj - 25)).
- Electro-thermal fixed point: a switching transient run at trial on-resistances gives the simulated FET dissipation
  P_cond (conduction + body diode), which scales linearly with Rds(Tj) / R_trial. With temperature-independent FET
  losses P_fixed (overlap + Coss + Qrr) and junction-to-ambient resistance Rth, the fixed point
      Tj = Ta + Rth * (P_cond * Rds(Tj)/R_trial + P_fixed)
  is a linear equation in Tj and is solved in closed form. Nominal and PVT corners then re-simulate once at the
  converged Rds(Tj); Monte Carlo samples solve the fixed point from their single transient.
- Component tolerances on inductance, capacitance, ESR, MOSFET Rds(on) and compensator R/C.
- Copper resistivity temperature dependence around wave-1's 100 C value: Rdc(T) = Rdc_100 * (1 + ALPHA_CU * (T - 100)),
  and MnZn saturation flux derating above 100 C: Bsat(T) = Bsat_100 * (1 - ALPHA_BS * max(0, T - 100)).
"""
from __future__ import annotations

import copy
import random

ALPHA_CU = 0.00393
ALPHA_BS = 0.005
TRIAL_DT = 35.0

TOLERANCES = {
    "inductor": 0.15,
    "capacitance": 0.20,
    "esr": 0.15,
    "rds_on": 0.10,
    "resistor": 0.01,
    "comp_cap": 0.05,
}


def corners(spec: dict) -> list[dict]:
    t = TOLERANCES
    return [
        {"name": "hot_min_vin", "vin": spec["vin_min"], "ta": spec["ta_max"],
         "dL": -t["inductor"], "dC": -t["capacitance"], "dESR": t["esr"], "dRds": t["rds_on"],
         "dR": -t["resistor"], "dCc": -t["comp_cap"]},
        {"name": "hot_max_vin", "vin": spec["vin_max"], "ta": spec["ta_max"],
         "dL": -t["inductor"], "dC": -t["capacitance"], "dESR": t["esr"], "dRds": t["rds_on"],
         "dR": t["resistor"], "dCc": t["comp_cap"]},
        {"name": "cold_max_vin", "vin": spec["vin_max"], "ta": spec["ta_min"],
         "dL": t["inductor"], "dC": t["capacitance"], "dESR": -t["esr"], "dRds": 0.0,
         "dR": -t["resistor"], "dCc": -t["comp_cap"]},
        {"name": "cold_min_vin", "vin": spec["vin_min"], "ta": spec["ta_min"],
         "dL": t["inductor"], "dC": t["capacitance"], "dESR": -t["esr"], "dRds": 0.0,
         "dR": t["resistor"], "dCc": t["comp_cap"]},
    ]


def nominal_point(spec: dict) -> dict:
    return {"name": "nominal", "vin": spec["vin_nom"], "ta": spec["ta_nom"],
            "dL": 0.0, "dC": 0.0, "dESR": 0.0, "dRds": 0.0, "dR": 0.0, "dCc": 0.0}


def mc_points(spec: dict, n: int) -> list[dict]:
    rng = random.Random(spec["mc_seed"])
    t = TOLERANCES
    pts = []
    for i in range(n):
        pts.append({
            "name": f"mc_{i:04d}",
            "vin": rng.uniform(spec["vin_min"], spec["vin_max"]),
            "ta": rng.uniform(spec["ta_min"], spec["ta_max"]),
            "dL": rng.uniform(-t["inductor"], t["inductor"]),
            "dC": rng.uniform(-t["capacitance"], t["capacitance"]),
            "dESR": rng.uniform(-t["esr"], t["esr"]),
            "dRds": rng.uniform(0.0, t["rds_on"]),
            "dR": rng.uniform(-t["resistor"], t["resistor"]),
            "dCc": rng.uniform(-t["comp_cap"], t["comp_cap"]),
        })
    return pts


def perturb(d0: dict, theta: dict) -> dict:
    d = copy.deepcopy(d0)
    d["ind"]["L"] = d0["ind"]["L"] * (1.0 + theta["dL"])
    for bank in ("cout", "cin"):
        d[bank]["C"] = d0[bank]["C"] * (1.0 + theta["dC"])
        d[bank]["ESR"] = d0[bank]["ESR"] * (1.0 + theta["dESR"])
    for fet in ("hs", "ls"):
        d[fet]["rds_on"] = d0[fet]["rds_on"] * (1.0 + theta["dRds"])
    d["comp"] = [(name, n1, n2, val * (1.0 + (theta["dR"] if name[0] == "r" else theta["dCc"])))
                 for name, n1, n2, val in d0["comp"]]
    return d


def solve_tj(ta: float, p_cond: float, p_fixed: float, r25: float, rt: float, alpha: float, rth: float) -> dict:
    """Closed-form electro-thermal fixed point from one transient run at trial resistance rt."""
    p_cond = max(0.0, p_cond)
    r = r25 / rt
    den = 1.0 - rth * p_cond * r * alpha
    if den <= 1e-9:
        return {"tj": 1e6, "rds": r25 * (1.0 + alpha * (1e6 - 25.0)), "p_total": 1e6, "runaway": True}
    tj = (ta + rth * (p_cond * r * (1.0 - 25.0 * alpha) + p_fixed)) / den
    if not (ta - 100.0 < tj < 400.0):
        return {"tj": 1e6, "rds": r25 * (1.0 + alpha * (1e6 - 25.0)), "p_total": 1e6, "runaway": True}
    rds = r25 * (1.0 + alpha * (tj - 25.0))
    p_total = p_cond * (rds / rt) + p_fixed
    return {"tj": tj, "rds": rds, "p_total": p_total, "runaway": False}
