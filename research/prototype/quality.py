"""Quality on the existing DC-DC grader: a feasible design's single-point hypervolume over full-load efficiency, board
footprint and BOM cost, against a fixed reference point per instance. No solver here: it reads grade results.

- Feasible: every check in the grade result passes.
- Objectives: efficiency_full_load_vin_nom and board_footprint as the grader measured them; BOM cost as the sum of the
  catalog prices of the parts the design uses (core set, both FETs, every capacitor; wire and the compensation network
  have no catalog price).
- Reference point: (eff_min, footprint_max, (1 + m) x reference BOM cost), the spec's own limits on the first two axes
  and, on cost, which has no limit in wave 1, the reference design's cost with the tier's slack m (easy 0.50, medium
  0.25, hard 0.12: the slack the generator gave the footprint limit).
- Q = product of the three normalised slacks inside that box. An axis scale cancels in a gap closed between designs, so
  only the reference point matters.
"""
from __future__ import annotations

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
    return ((eff - e0) / (1 - e0)) * ((f0 - fp) / f0) * ((c0 - cost) / c0)


def gap_closed(q: float, q_ref: float, q_best: float) -> float | None:
    """(Q - Q_ref) / (Q_best - Q_ref); None when the search found nothing better than the reference."""
    if q_best <= q_ref:
        return None
    return (q - q_ref) / (q_best - q_ref)


def hypervolume_3d(points, ref_point) -> float:
    """Exact 3-D hypervolume of a set of (eff, fp, cost) points against (e0, f0, c0), maximising efficiency and
    minimising the rest, in normalised units; slices the efficiency axis at every distinct value."""
    if not points:
        return 0.0
    e0, f0, c0 = ref_point
    pts = sorted((((e - e0) / (1 - e0), (f0 - f) / f0, (c0 - c) / c0) for e, f, c in points
                  if e > e0 and f < f0 and c < c0), reverse=True)
    if not pts:
        return 0.0
    total = 0.0
    for i in range(1, len(pts)):
        total += (pts[i - 1][0] - pts[i][0]) * _area2d(pts[:i])
    return total + pts[-1][0] * _area2d(pts)


def _area2d(pts) -> float:
    """Union area of the rectangles [0, x] x [0, y] (x = footprint slack, y = cost slack), sweeping x from high to low."""
    area, cur_x, max_y = 0.0, 0.0, 0.0
    for _, x, y in sorted(pts, key=lambda p: -p[1]):
        if cur_x > x:
            area += (cur_x - x) * max_y
        cur_x = x
        max_y = max(max_y, y)
    return area + cur_x * max_y
