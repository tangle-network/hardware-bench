"""Robustness corners, morphological etch bias and planar mesh refinement for the v2 RF family.

Reuses wave-1 hwbench/rf/sim.py unchanged. A corner perturbs the substrate (er, h) or the copper raster (+-1 cell
morphological dilation/erosion). The mesh check halves grid_mm (doubling x/y mesh lines, 4x board-plane cells) and
doubles the integer rectangle coordinates, which aligns exactly with the layout raster.
"""
from __future__ import annotations

import copy
from collections import deque

import numpy as np

ER_TOL = 0.03
H_TOL = 0.05


def _morph(ras: np.ndarray, dilate: bool) -> np.ndarray:
    """3x3 square structuring element with False outside the board."""
    p = np.pad(ras, 1, mode="constant", constant_values=False)
    out = np.full(ras.shape, not dilate, dtype=bool)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            w = p[1 + dx:1 + dx + ras.shape[0], 1 + dy:1 + dy + ras.shape[1]]
            out = (out | w) if dilate else (out & w)
    return out


def etch_raster(ras: np.ndarray, spec: dict, sign: int) -> np.ndarray:
    """Apply +-1 cell etch bias to the copper raster; the port-edge contact rows stay fixed to the feed width."""
    if sign == 0:
        return ras.copy()
    nx, _ = ras.shape
    out = _morph(ras, sign > 0)
    g = spec["rules"]["grid_mm"]
    for side in ("p1", "p2"):
        pt = spec["ports"][side]
        a, b = int(round(pt["y_lo_mm"] / g)), int(round(pt["y_hi_mm"] / g))
        col = 0 if side == "p1" else nx - 1
        out[col, :] = False
        out[col, a:b] = ras[col, a:b]
    return out


def connected(ras: np.ndarray, spec: dict) -> bool:
    """True when port 1 and port 2 edge cells belong to the same copper component (8-connected)."""
    if not ras.any():
        return False
    g = spec["rules"]["grid_mm"]
    nx, ny = ras.shape
    p1, p2 = spec["ports"]["p1"], spec["ports"]["p2"]
    starts = [(0, j) for j in range(int(round(p1["y_lo_mm"] / g)), int(round(p1["y_hi_mm"] / g))) if ras[0, j]]
    targets = {(nx - 1, j) for j in range(int(round(p2["y_lo_mm"] / g)), int(round(p2["y_hi_mm"] / g))) if ras[nx - 1, j]}
    seen = set(starts)
    q = deque(starts)
    while q:
        i, j = q.popleft()
        if (i, j) in targets:
            return True
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                ni, nj = i + di, j + dj
                if 0 <= ni < nx and 0 <= nj < ny and ras[ni, nj] and (ni, nj) not in seen:
                    seen.add((ni, nj))
                    q.append((ni, nj))
    return False


def corners(spec: dict) -> list[dict]:
    sub = spec["substrate"]
    return [
        {"name": "er_lo_h_lo", "er": sub["er"] * (1.0 - ER_TOL), "h_mm": sub["h_mm"] * (1.0 - H_TOL), "etch": 0},
        {"name": "er_hi_h_hi", "er": sub["er"] * (1.0 + ER_TOL), "h_mm": sub["h_mm"] * (1.0 + H_TOL), "etch": 0},
        {"name": "etch_plus_1", "er": sub["er"], "h_mm": sub["h_mm"], "etch": 1},
        {"name": "etch_minus_1", "er": sub["er"], "h_mm": sub["h_mm"], "etch": -1},
    ]


def corner_spec_and_rects(spec: dict, rects: list, ras: np.ndarray, corner: dict) -> tuple[dict, list]:
    s = copy.deepcopy(spec)
    s["substrate"]["er"] = corner["er"]
    s["substrate"]["h_mm"] = corner["h_mm"]
    if corner["etch"] == 0:
        return s, rects
    etched = etch_raster(ras, spec, corner["etch"])
    if not connected(etched, s):
        raise ValueError(f"etch {corner['etch']:+d} disconnects the ports")
    from ..rf import sim
    return s, sim.merge(etched)


def refined_spec_and_rects(spec: dict, rects: list, div: int = 2) -> tuple[dict, list]:
    s = copy.deepcopy(spec)
    s["rules"]["grid_mm"] = spec["rules"]["grid_mm"] / div
    return s, [[x0 * div, y0 * div, x1 * div, y1 * div] for x0, y0, x1, y1 in rects]
