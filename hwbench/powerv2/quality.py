"""Quality and reward for the v2 power family.

Quality Q of a feasible design is the single-point hypervolume over (full-load efficiency, board footprint, BOM cost)
against the instance's reference point, in the same normalised units as research/prototype/quality.py. Reward is the
gap closed over the hidden best known, clipped to [0, 1]; an infeasible design or one outside the reference box
scores 0.
"""
from __future__ import annotations

import math

TIER_SLACK = {"easy": 0.50, "medium": 0.25, "hard": 0.12}


def bom_cost(design: dict, spec: dict) -> float:
    p = spec["parts"]
    c = p["cores"][design["inductor"]["core"]]["cost"] + p["mosfets"][design["high_side"]]["cost"] \
        + p["mosfets"][design["low_side"]]["cost"]
    for bank in ("output_caps", "input_caps"):
        for e in design[bank]:
            c += e["count"] * p["caps"][e["part"]]["cost"]
    return round(c, 9)


def check_value(result: dict, name: str) -> float:
    return next(c["value"] for c in result["checks"] if c["name"] == name)


def objectives(result: dict, design: dict, spec: dict) -> tuple[float, float, float]:
    """(efficiency, footprint mm^2, BOM cost USD)."""
    return (check_value(result, "efficiency_full_load_vin_nom"), check_value(result, "board_footprint"),
            bom_cost(design, spec))


def reference_point(spec: dict, reference_design: dict) -> tuple[float, float, float]:
    m = TIER_SLACK[spec["tier"]]
    return spec["eff_min"], spec["footprint_max"], (1 + m) * bom_cost(reference_design, spec)


def quality(obj: tuple[float, float, float], ref_point: tuple[float, float, float]) -> float:
    """Single-point hypervolume in normalised units; <= 0 outside the reference box."""
    eff, fp, cost = obj
    e0, f0, c0 = ref_point
    q = ((eff - e0) / (1 - e0)) * ((f0 - fp) / f0) * ((c0 - cost) / c0)
    return round(q, 9)


def gap_closed(q: float, q_ref: float, q_best: float) -> float:
    """(Q - Q_ref) / (Q_best - Q_ref), clipped to [0, 1]; 0 outside the reference box or when infeasible."""
    if not math.isfinite(q) or q <= 0.0:
        return 0.0
    if q_best <= q_ref:
        return 1.0 if q >= q_ref else 0.0
    return round(min(1.0, max(0.0, (q - q_ref) / (q_best - q_ref))), 9)
