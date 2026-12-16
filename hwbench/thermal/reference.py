"""Reference heat-frame designs for the generator (never shipped to the agent or the checker box).

The reference is a density-based topology optimization (SIMP with a density filter and optimality-criteria
updates) of the frame layout on a 1 mm grid, solved with bilinear finite elements of the same plate model the
grader solves in Elmer. The objective is a p-norm of each component's footprint-mean temperature rise divided by
its allowed rise, so the optimizer balances all parts. The grey field is cut to the mass budget by ranking cells,
and the binary layout is written as axis-aligned rectangles (frame polygons).
"""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

KE = np.array([[4, -1, -2, -1], [-1, 4, -1, -2], [-2, -1, 4, -1], [-1, -2, -1, 4]], dtype=float) / 6.0


def _overlap(a0, a1, b0, b1):
    return np.maximum(0.0, np.minimum(a1, b1) - np.maximum(a0, b0))


class Plate:
    """Q4 finite-element model of the card on a uniform grid of square cells."""

    def __init__(self, inst: dict, cell: float = 1.0):
        W, H = float(inst["board"]["w_mm"]), float(inst["board"]["h_mm"])
        self.nx, self.ny, self.a = int(round(W / cell)), int(round(H / cell)), cell
        nx, ny = self.nx, self.ny
        self.ne, self.nn = nx * ny, (nx + 1) * (ny + 1)
        jj, ii = np.divmod(np.arange(self.ne), nx)
        self.ii, self.jj = ii, jj
        n0 = jj * (nx + 1) + ii
        self.edof = np.stack([n0, n0 + 1, n0 + nx + 2, n0 + nx + 1], axis=1)
        self.iK = np.repeat(self.edof, 4, axis=1).ravel()
        self.jK = np.tile(self.edof, (1, 4)).ravel()
        x0, x1 = ii * cell, (ii + 1) * cell
        y0, y1 = jj * cell, (jj + 1) * cell
        # clamp edges (Robin): h L / 6 [[2, 1], [1, 2]] on each boundary element edge, L in m
        rows, cols, vals = [], [], []
        for c in inst["clamps"]:
            ie = np.arange(nx)
            L = _overlap(ie * cell, (ie + 1) * cell, c["x0"], c["x1"]) * 1e-3
            row = 0 if c["edge"] == "bottom" else ny
            na, nb = row * (nx + 1) + ie, row * (nx + 1) + ie + 1
            m = c["h_w_mk"] * L / 6.0
            for p, q, f in ((na, na, 2), (nb, nb, 2), (na, nb, 1), (nb, na, 1)):
                rows.append(p); cols.append(q); vals.append(f * m)
        self.KR = sp.coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                                shape=(self.nn, self.nn)).tocsc()
        # per component: unit-power nodal load, footprint-mean weights, footprint node mask
        nc = len(inst["components"])
        self.F1 = np.zeros((nc, self.nn))
        C = np.zeros((nc, self.nn))
        nxn, nyn = np.meshgrid(np.arange(nx + 1) * cell, np.arange(ny + 1) * cell)
        nxn, nyn = nxn.ravel(), nyn.ravel()
        self.node_masks = []
        for j, c in enumerate(inst["components"]):
            A = (c["x1"] - c["x0"]) * (c["y1"] - c["y0"])
            ov = _overlap(x0, x1, c["x0"], c["x1"]) * _overlap(y0, y1, c["y0"], c["y1"]) / A
            np.add.at(self.F1[j], self.edof.ravel(), np.repeat(ov / 4.0, 4))
            np.add.at(C[j], self.edof.ravel(), np.repeat(ov / 4.0, 4))
            self.node_masks.append((nxn >= c["x0"] - 1e-9) & (nxn <= c["x1"] + 1e-9)
                                   & (nyn >= c["y0"] - 1e-9) & (nyn <= c["y1"] + 1e-9))
        self.C = sp.csr_matrix(C)
        # cells the frame may occupy: no overlap with any keep-out
        design = np.ones(self.ne, dtype=bool)
        for k in inst["keepouts"]:
            design &= ~((_overlap(x0, x1, k["x0"], k["x1"]) * _overlap(y0, y1, k["y0"], k["y1"])) > 0)
        self.design = design

    def solve(self, kcell: np.ndarray, F: np.ndarray):
        sK = (KE.ravel()[None, :] * kcell[:, None]).ravel()
        K = sp.csc_matrix((sK, (self.iK, self.jK)), shape=(self.nn, self.nn)) + self.KR
        lu = spla.splu(K)
        return lu, lu.solve(F)

    def rises(self, frame_cells: np.ndarray, gb: float, gf: float, powers: np.ndarray) -> np.ndarray:
        """Footprint-max nodal temperature rise above the wall for a binary layout (bool per cell)."""
        _, T = self.solve(gb + gf * frame_cells.astype(float), powers @ self.F1)
        return np.array([T[m].max() for m in self.node_masks])


def _filter(p: Plate, rmin: float):
    r = int(np.ceil(rmin)) - 1
    rows, cols, vals = [], [], []
    for di in range(-r, r + 1):
        for dj in range(-r, r + 1):
            w = rmin - np.hypot(di, dj)
            if w <= 0:
                continue
            i2, j2 = p.ii + di, p.jj + dj
            ok = (i2 >= 0) & (i2 < p.nx) & (j2 >= 0) & (j2 < p.ny)
            rows.append(np.nonzero(ok)[0]); cols.append((j2 * p.nx + i2)[ok]); vals.append(np.full(ok.sum(), w))
    Hm = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(p.ne, p.ne))
    return Hm, np.asarray(Hm.sum(axis=1)).ravel()


def optimize(p: Plate, gb: float, gf: float, powers: np.ndarray, allowed: np.ndarray, n_cells: int,
             rmin: float = 2.5, pnorm: float = 8.0, schedule=((1.0, 30), (2.0, 30), (3.0, 60), (4.0, 30))) -> np.ndarray:
    """SIMP topology optimization; returns the filtered cell densities in [0, 1]."""
    Hm, Hs = _filter(p, rmin)
    mask = p.design.astype(float)
    F = powers @ p.F1
    vol = float(n_cells)
    x = mask * vol / mask.sum()
    move = 0.15
    xP = x
    for pen, iters in schedule:
        for _ in range(iters):
            xP = mask * (Hm @ x) / Hs
            lu, T = p.solve(gb + gf * xP ** pen, F)
            r = (p.C @ T) / allowed
            J = float(np.sum(r ** pnorm) ** (1.0 / pnorm))
            dJdT = p.C.T @ ((r / J) ** (pnorm - 1) / allowed)
            lam = lu.solve(np.asarray(dJdT).ravel())
            ce = np.einsum("ei,ij,ej->e", lam[p.edof], KE, T[p.edof])
            dphys = -pen * np.maximum(xP, 1e-9) ** (pen - 1) * gf * ce
            dc = Hm.T @ (dphys * mask / Hs)
            dv = Hm.T @ (mask / Hs)
            dc = np.minimum(dc, -1e-30)
            lo, hi = 1e-40, 1e40
            for _ in range(200):
                lmid = np.sqrt(lo * hi)
                xn = np.clip(x * np.sqrt(-dc / (lmid * np.maximum(dv, 1e-30))), np.maximum(0, x - move), np.minimum(1, x + move))
                xn *= mask
                if np.sum(mask * (Hm @ xn) / Hs) > vol:
                    lo = lmid
                else:
                    hi = lmid
                if hi / lo < 1 + 1e-6:
                    break
            x = xn
    return mask * (Hm @ x) / Hs


def top_cells(p: Plate, density: np.ndarray, n: int) -> np.ndarray:
    """Binary layout: the n designable cells with the highest density (ties broken by cell index)."""
    d = np.round(np.where(p.design, density, -1.0), 6)
    order = np.lexsort((np.arange(p.ne), -d))
    sel = np.zeros(p.ne, dtype=bool)
    sel[order[:max(0, min(n, int(p.design.sum())))]] = True
    return sel


def rectangles(p: Plate, cells: np.ndarray) -> list[list[list[float]]]:
    """Merge a binary cell layout into axis-aligned rectangles (frame polygons, mm)."""
    grid = cells.reshape(p.ny, p.nx)
    out, active = [], {}
    for j in range(p.ny + 1):
        runs = set()
        if j < p.ny:
            row = np.concatenate([[False], grid[j], [False]]).astype(int)
            d = np.diff(row)
            runs = set(zip(np.nonzero(d == 1)[0].tolist(), np.nonzero(d == -1)[0].tolist()))
        for key in [k for k in active if k not in runs]:
            i0, i1 = key
            out.append((i0, active.pop(key), i1, j))
        for key in runs:
            active.setdefault(key, j)
    a = p.a
    return [[[i0 * a, j0 * a], [i1 * a, j0 * a], [i1 * a, j1 * a], [i0 * a, j1 * a]] for i0, j0, i1, j1 in sorted(out)]


def bars(inst: dict, p: Plate, area_budget_mm2: float) -> list[list[list[float]]]:
    """A quick textbook layout: one straight bar per component to its nearest clamped edge, width in
    proportion to the component's power, total area within the budget, cut around the keep-outs.
    Used only as a difficulty probe."""
    H = inst["board"]["h_mm"]
    plan = []
    for c in inst["components"]:
        cx, cy = (c["x0"] + c["x1"]) / 2, (c["y0"] + c["y1"]) / 2
        best = None
        for cl in inst["clamps"]:
            ey = 0.0 if cl["edge"] == "bottom" else H
            x = min(max(cx, cl["x0"] + 1), cl["x1"] - 1)
            dist = abs(cy - ey) + abs(x - cx)
            if best is None or dist < best[0]:
                best = (dist, x, ey)
        plan.append((c, best[1], best[2]))
    xc, yc = (p.ii + 0.5) * p.a, (p.jj + 0.5) * p.a
    n_max = int(area_budget_mm2 / p.a ** 2)

    def cells(scale):
        sel = np.zeros(p.ne, dtype=bool)
        for c, x, ey in plan:
            w = c["power_w"] * scale
            ya, yb = (0.0, c["y1"]) if ey == 0.0 else (c["y0"], H)
            sel |= (np.abs(xc - x) <= w / 2) & (yc >= ya) & (yc <= yb)
        return sel & p.design

    lo, hi = 0.0, 1e3
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cells(mid).sum() <= n_max else (lo, mid)
    return rectangles(p, cells(lo))
