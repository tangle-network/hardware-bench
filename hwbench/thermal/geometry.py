"""Reads and checks the submitted heat-frame outline (design/frame.json) against the geometry rules.

A rule break here (malformed file, a vertex outside the card, a self-intersecting outline, too many vertices)
is a DesignError: the design fails with reward 0.
"""
from __future__ import annotations

import json
import math

import numpy as np

from ..common import DesignError

MAX_POLYGONS = 1000
MAX_VERTS_PER_POLYGON = 400
MAX_VERTS_TOTAL = 20000
MIN_EDGE_MM = 0.1
MIN_AREA_MM2 = 0.01


def _signed_area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def _self_intersects(p: np.ndarray) -> bool:
    """True when two non-adjacent edges of the closed outline touch or cross."""
    n = len(p)
    a = p
    b = np.roll(p, -1, axis=0)
    scale = max(1.0, float(np.abs(p).max()))
    eps = 1e-12 * scale * scale

    def orient(p0, p1, q):
        return (p1[..., 0] - p0[..., 0]) * (q[..., 1] - p0[..., 1]) - (p1[..., 1] - p0[..., 1]) * (q[..., 0] - p0[..., 0])

    def on_seg(p0, p1, q):
        return ((np.minimum(p0[..., 0], p1[..., 0]) - 1e-9 <= q[..., 0]) & (q[..., 0] <= np.maximum(p0[..., 0], p1[..., 0]) + 1e-9)
                & (np.minimum(p0[..., 1], p1[..., 1]) - 1e-9 <= q[..., 1]) & (q[..., 1] <= np.maximum(p0[..., 1], p1[..., 1]) + 1e-9))

    for i in range(n - 2):
        j = np.arange(i + 2, n)
        if i == 0:
            j = j[j != n - 1]  # edge n-1 shares vertex 0 with edge 0
        if j.size == 0:
            continue
        pi, qi = a[i][None, :], b[i][None, :]
        pj, qj = a[j], b[j]
        d1 = orient(pj, qj, pi)
        d2 = orient(pj, qj, qi)
        d3 = orient(pi, qi, pj)
        d4 = orient(pi, qi, qj)
        proper = (((d1 > eps) & (d2 < -eps)) | ((d1 < -eps) & (d2 > eps))) & \
                 (((d3 > eps) & (d4 < -eps)) | ((d3 < -eps) & (d4 > eps)))
        touch = ((np.abs(d1) <= eps) & on_seg(pj, qj, pi)) | ((np.abs(d2) <= eps) & on_seg(pj, qj, qi)) | \
                ((np.abs(d3) <= eps) & on_seg(pi, qi, pj)) | ((np.abs(d4) <= eps) & on_seg(pi, qi, qj))
        if np.any(proper | touch):
            return True
    return False


def load_polygons(text: str, inst: dict) -> list[list[list[float]]]:
    """Parse frame.json and return the cleaned outlines (lists of [x, y] in mm, counter-clockwise)."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DesignError(f"frame.json is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("polygons"), list):
        raise DesignError('frame.json must be an object with a "polygons" list')
    polys = data["polygons"]
    if len(polys) > MAX_POLYGONS:
        raise DesignError(f"{len(polys)} polygons; at most {MAX_POLYGONS} allowed")
    W, H = inst["board"]["w_mm"], inst["board"]["h_mm"]
    out, total = [], 0
    for k, poly in enumerate(polys):
        if not isinstance(poly, list):
            raise DesignError(f"polygon {k} is not a list of [x, y] points")
        pts = []
        for v in poly:
            if (not isinstance(v, (list, tuple)) or len(v) != 2
                    or any(isinstance(c, bool) or not isinstance(c, (int, float)) for c in v)):
                raise DesignError(f"polygon {k}: every vertex must be [x, y] numbers in mm")
            x, y = float(v[0]), float(v[1])
            if not (math.isfinite(x) and math.isfinite(y)):
                raise DesignError(f"polygon {k}: non-finite vertex")
            if x < -1e-9 or x > W + 1e-9 or y < -1e-9 or y > H + 1e-9:
                raise DesignError(f"polygon {k}: vertex ({x:g}, {y:g}) lies outside the card [0, {W:g}] x [0, {H:g}] mm")
            pts.append((min(max(x, 0.0), W), min(max(y, 0.0), H)))
        clean = []
        for p in pts:
            if not clean or p != clean[-1]:
                clean.append(p)
        if len(clean) > 1 and clean[0] == clean[-1]:
            clean.pop()
        if len(clean) < 3:
            raise DesignError(f"polygon {k}: needs at least 3 distinct vertices")
        if len(clean) > MAX_VERTS_PER_POLYGON:
            raise DesignError(f"polygon {k}: {len(clean)} vertices; at most {MAX_VERTS_PER_POLYGON} allowed")
        total += len(clean)
        if total > MAX_VERTS_TOTAL:
            raise DesignError(f"more than {MAX_VERTS_TOTAL} vertices in total")
        arr = np.array(clean, dtype=float)
        edges = np.linalg.norm(np.roll(arr, -1, axis=0) - arr, axis=1)
        if edges.min() < MIN_EDGE_MM:
            raise DesignError(f"polygon {k}: an edge is shorter than {MIN_EDGE_MM} mm")
        area = _signed_area(arr)
        if abs(area) < MIN_AREA_MM2:
            raise DesignError(f"polygon {k}: area below {MIN_AREA_MM2} mm^2")
        if _self_intersects(arr):
            raise DesignError(f"polygon {k}: the outline intersects itself")
        if area < 0:
            arr = arr[::-1]
        out.append(arr.tolist())
    return out
