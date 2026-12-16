#!/usr/bin/env python3
"""hardware-bench RF kit: simulate a microstrip layout exactly as the grader does.

This one file is both the grader's simulation model and the kit the agent receives (/app/kit/rfsim.py).
It reads the instance spec and design/layout.json, checks the layout rules, builds the openEMS (FDTD) model,
runs it and writes the 2-port S-parameters (port 1 excited) to <out>/sparams.json.

usage: python3 rfsim.py --spec /app/spec.json --design /app/design --out /tmp/run1 [--threads 4]

Model (every number comes from spec.json):
  - board: metal rectangles on the top of a substrate of thickness h, relative permittivity er and loss
    tangent tand (modelled as a constant conductivity kappa = 2 pi f_tand eps0 er tand), ground plane (PEC)
    under it. Metal is a zero-thickness perfect conductor. Units are mm.
  - the layout is rasterised on the grid (spec.rules.grid_mm); the FDTD mesh in the board plane is exactly that
    grid, so the mesh does not depend on the design.
  - ports: the grader adds a straight feed line of the stated width outside each board edge (length
    sim.feed_mm), driven and terminated by openEMS microstrip ports (AddMSLPort, 50 ohm reference) whose
    absorbing PML ends lie inside the feed; the excitation sits sim.feed_shift_mm in from the outer end and the
    measurement plane sim.meas_before_board_mm outside the board edge, several substrate heights from both.
  - outside the board in y the substrate and the mesh continue for sim.side_mm (graded cells); air above for
    sim.air_mm; Mur absorbing boundaries on the sides and top, PML_8 at both feed ends, PEC ground below.
  - excitation: Gaussian pulse covering [f_min, f_max]; graded instances run exactly sim.max_timesteps
    with sim.end_criteria = 0 (openEMS checks the energy criterion on a wall-clock schedule, so it is not
    reproducible); the generator uses the criterion only to measure how long its reference takes to decay.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from pathlib import Path

import numpy as np


class LayoutError(Exception):
    """The layout file is malformed or breaks a layout rule."""


# ---------------------------------------------------------------- layout rules and rasterisation

def _num(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
        raise LayoutError(f"{what} must be a finite number, got {v!r}")
    return float(v)


def load_layout(spec: dict, design_dir: Path) -> dict:
    """Read design/layout.json, check every rule, return the raster and the merged rectangles (grid units)."""
    rules, board = spec["rules"], spec["board"]
    g = rules["grid_mm"]
    p = Path(design_dir) / "layout.json"
    if not p.is_file():
        raise LayoutError("missing design/layout.json")
    try:
        lay = json.loads(p.read_text())
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise LayoutError(f"layout.json is not valid JSON: {exc}") from exc
    if not isinstance(lay, dict) or not isinstance(lay.get("rects"), list):
        raise LayoutError('layout.json must be an object with a "rects" list')
    rects = lay["rects"]
    if not 1 <= len(rects) <= rules["max_rects"]:
        raise LayoutError(f"rects must hold 1..{rules['max_rects']} rectangles, got {len(rects)}")
    nx, ny = int(round(board["L_mm"] / g)), int(round(board["W_mm"] / g))
    ras = np.zeros((nx, ny), dtype=bool)
    for i, r in enumerate(rects):
        if not isinstance(r, list) or len(r) != 4:
            raise LayoutError(f"rects[{i}] must be [x0, y0, x1, y1] in mm")
        q = []
        for j, v in enumerate(r):
            v = _num(v, f"rects[{i}][{j}]") / g
            if abs(v - round(v)) > 1e-6:
                raise LayoutError(f"rects[{i}] coordinate {r[j]} is not on the {g} mm grid")
            q.append(int(round(v)))
        x0, y0, x1, y1 = q
        if not (x0 < x1 and y0 < y1):
            raise LayoutError(f"rects[{i}] must have x0 < x1 and y0 < y1")
        if x0 < 0 or y0 < 0 or x1 > nx or y1 > ny:
            raise LayoutError(f"rects[{i}] {r} leaves the board [0, {board['L_mm']}] x [0, {board['W_mm']}] mm")
        ras[x0:x1, y0:y1] = True
    k_w = int(round(rules["min_width_mm"] / g))
    k_s = int(round(rules["min_gap_mm"] / g))
    # width: every metal cell must lie in a k_w x k_w all-metal square (inside the board or the feed lines)
    padm = _pad(ras, spec, k_w)
    bad_w = ras & ~_crop(_covered(padm, k_w), k_w, ras.shape)
    if bad_w.any():
        x, y = np.argwhere(bad_w)[0]
        raise LayoutError(f"metal narrower than min_width {rules['min_width_mm']} mm near ({x * g:.2f}, {y * g:.2f}) mm "
                          f"({int(bad_w.sum())} cells)")
    # gap: every empty board cell must lie in a k_s x k_s all-empty square (outside the board counts as empty
    # except the feed lines)
    pade = ~_pad(ras, spec, k_s)
    bad_s = ~ras & ~_crop(_covered(pade, k_s), k_s, ras.shape)
    if bad_s.any():
        x, y = np.argwhere(bad_s)[0]
        raise LayoutError(f"gap narrower than min_gap {rules['min_gap_mm']} mm near ({x * g:.2f}, {y * g:.2f}) mm "
                          f"({int(bad_s.sum())} cells)")
    if not ras.any():
        raise LayoutError("layout has no metal")
    return {"raster": ras, "rects": merge(ras), "n_input_rects": len(rects)}


def _feed_rows(spec, side):
    g = spec["rules"]["grid_mm"]
    pt = spec["ports"][side]
    return int(round(pt["y_lo_mm"] / g)), int(round(pt["y_hi_mm"] / g))


def _pad(ras, spec, k):
    """Pad the raster by k cells: empty, except the two feed lines, which continue across the x pads."""
    nx, ny = ras.shape
    out = np.zeros((nx + 2 * k, ny + 2 * k), dtype=bool)
    out[k:k + nx, k:k + ny] = ras
    a, b = _feed_rows(spec, "p1")
    out[:k, k + a:k + b] = True
    a, b = _feed_rows(spec, "p2")
    out[k + nx:, k + a:k + b] = True
    return out


def _crop(a, k, shape):
    return a[k:k + shape[0], k:k + shape[1]]


def _covered(m, k):
    """Cells of boolean array m that lie inside some k x k window that is entirely True."""
    if k <= 1:
        return m.copy()
    c = np.zeros((m.shape[0] + 1, m.shape[1] + 1), dtype=np.int64)
    c[1:, 1:] = np.cumsum(np.cumsum(m, 0), 1)
    full = (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) == k * k  # window anchored at its low corner
    d = np.zeros((full.shape[0] + 1, full.shape[1] + 1), dtype=np.int64)
    d[1:, 1:] = np.cumsum(np.cumsum(full, 0), 1)
    out = np.zeros(m.shape, dtype=bool)
    # cell (i, j) is covered if any anchor in [i-k+1, i] x [j-k+1, j] is full
    nx, ny = m.shape
    I = np.arange(nx)[:, None]
    J = np.arange(ny)[None, :]
    i1 = np.clip(I + 1, 0, full.shape[0]); i0 = np.clip(I - k + 1, 0, full.shape[0])
    j1 = np.clip(J + 1, 0, full.shape[1]); j0 = np.clip(J - k + 1, 0, full.shape[1])
    out[:] = (d[i1, j1] - d[i0, j1] - d[i1, j0] + d[i0, j0]) > 0
    return out


def merge(ras: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Canonical rectangle cover of a raster: runs in y per column, merged across identical adjacent columns."""
    nx, _ = ras.shape
    out, open_ = [], {}
    for i in range(nx + 1):
        runs = set()
        if i < nx:
            col = np.concatenate([[False], ras[i], [False]])
            dif = np.flatnonzero(col[1:] != col[:-1])
            runs = set(zip(dif[::2].tolist(), dif[1::2].tolist()))
        for run in list(open_):
            if run not in runs:
                out.append((open_.pop(run), run[0], i, run[1]))
        for run in runs:
            open_.setdefault(run, i)
    return sorted(out)


# ---------------------------------------------------------------- mesh

def _graded(start, stop, first, ratio, cap):
    """Lines from start to stop (exclusive of start), cell sizes growing geometrically from first up to cap."""
    sgn = 1 if stop > start else -1
    lines, x, step = [], start, first
    while True:
        step = min(step * ratio, cap)
        if abs(stop - (x + sgn * step)) < 0.5 * step or sgn * (x + sgn * step - stop) >= 0:
            lines.append(stop)
            return lines
        x += sgn * step
        lines.append(x)


def mesh_lines(spec: dict) -> dict:
    s, b, sub = spec["sim"], spec["board"], spec["substrate"]
    g = spec["rules"]["grid_mm"]
    L, W, F = b["L_mm"], b["W_mm"], s["feed_mm"]
    nfx = int(round(F / g))
    x = np.round(np.arange(-nfx, int(round(L / g)) + nfx + 1) * g, 6)
    yb = np.arange(0, int(round(W / g)) + 1) * g
    lo = _graded(0.0, -s["side_mm"], g, s["grade_ratio"], s["side_cap_mm"])
    hi = _graded(W, W + s["side_mm"], g, s["grade_ratio"], s["side_cap_mm"])
    y = np.round(np.concatenate([lo[::-1], yb, hi]), 6)
    h = sub["h_mm"]
    zs = np.linspace(0, h, s["sub_cells"] + 1)
    za = _graded(h, h + s["air_mm"], h / s["sub_cells"], s["grade_ratio"], s["air_cap_mm"])
    z = np.round(np.concatenate([zs, za]), 6)
    return {"x": x, "y": y, "z": z}


def freqs(spec: dict) -> np.ndarray:
    s = spec["sim"]
    return np.linspace(s["f_min_hz"], s["f_max_hz"], s["n_freq"])


# ---------------------------------------------------------------- the openEMS run

def simulate(spec: dict, layout: dict, work: Path, threads: int = 4) -> dict:
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS
    from openEMS.physical_constants import EPS0

    s, b, sub = spec["sim"], spec["board"], spec["substrate"]
    g = spec["rules"]["grid_mm"]
    L, W, F, h = b["L_mm"], b["W_mm"], s["feed_mm"], sub["h_mm"]
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    simdir = work / "openems"

    fdtd = openEMS(NrTS=int(s["max_timesteps"]), EndCriteria=float(s["end_criteria"]))
    f0 = 0.5 * (s["f_min_hz"] + s["f_max_hz"])
    fc = 0.5 * (s["f_max_hz"] - s["f_min_hz"])
    fdtd.SetGaussExcite(f0, fc)
    fdtd.SetBoundaryCond(["PML_8", "PML_8", "MUR", "MUR", "PEC", "MUR"])
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    grid = csx.GetGrid()
    grid.SetDeltaUnit(1e-3)
    m = mesh_lines(spec)
    for ax in "xyz":
        grid.SetLines(ax, m[ax])
    kappa = 2 * math.pi * sub["f_tand_hz"] * EPS0 * sub["er"] * sub["tand"]
    mat = csx.AddMaterial("substrate", epsilon=sub["er"], kappa=kappa)
    mat.AddBox([-F, -s["side_mm"], 0], [L + F, W + s["side_mm"], h], priority=0)
    pec = csx.AddMetal("PEC")
    for x0, y0, x1, y1 in layout["rects"]:
        pec.AddBox([x0 * g, y0 * g, h], [x1 * g, y1 * g, h], priority=10)
    p1, p2 = spec["ports"]["p1"], spec["ports"]["p2"]
    meas = F - s["meas_before_board_mm"]  # measurement plane well clear of the excitation and the board
    port1 = fdtd.AddMSLPort(1, pec, [-F, p1["y_lo_mm"], h], [0, p1["y_hi_mm"], 0], "x", "z", excite=-1,
                            FeedShift=s["feed_shift_mm"], MeasPlaneShift=meas, priority=10)
    port2 = fdtd.AddMSLPort(2, pec, [L + F, p2["y_lo_mm"], h], [L, p2["y_hi_mm"], 0], "x", "z",
                            MeasPlaneShift=meas, priority=10)
    t0 = time.time()
    try:
        fdtd.Run(str(simdir), cleanup=True, verbose=0, numThreads=int(threads))
    except TypeError:  # older bindings without numThreads
        fdtd.Run(str(simdir), cleanup=True, verbose=0)
    wall = time.time() - t0
    f = freqs(spec)
    port1.CalcPort(str(simdir), f, ref_impedance=50)
    port2.CalcPort(str(simdir), f, ref_impedance=50)
    s11 = port1.uf_ref / port1.uf_inc
    s21 = port2.uf_ref / port1.uf_inc
    ut = np.loadtxt(simdir / "port_ut1A", comments="%") if (simdir / "port_ut1A").exists() else None
    t_end = float(ut[-1, 0]) if ut is not None and ut.ndim == 2 and len(ut) else None
    cells = len(m["x"]) * len(m["y"]) * len(m["z"])
    return {
        "f_hz": f.tolist(),
        "s11_re": np.real(s11).tolist(), "s11_im": np.imag(s11).tolist(),
        "s21_re": np.real(s21).tolist(), "s21_im": np.imag(s21).tolist(),
        "stats": {"cells": cells, "mesh": [len(m["x"]), len(m["y"]), len(m["z"])], "wall_s": round(wall, 1),
                  "sim_time_ns": None if t_end is None else round(t_end * 1e9, 3), "threads": int(threads),
                  "rects_simulated": len(layout["rects"])},
    }


def db(re_, im_):
    a = np.hypot(np.asarray(re_), np.asarray(im_))
    return 20 * np.log10(np.maximum(a, 1e-12))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--spec", required=True)
    ap.add_argument("--design", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--threads", type=int, default=int(os.environ.get("HWBENCH_SIM_THREADS", "4")))
    ap.add_argument("--check-only", action="store_true", help="check the layout rules without simulating")
    a = ap.parse_args()
    spec = json.loads(Path(a.spec).read_text())
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        lay = load_layout(spec, Path(a.design))
    except LayoutError as exc:
        (out / "layout_error.txt").write_text(str(exc) + "\n")
        print(f"LAYOUT ERROR: {exc}")
        raise SystemExit(3)
    print(f"layout ok: {lay['n_input_rects']} rectangles, {int(lay['raster'].sum())} metal cells")
    if a.check_only:
        return
    res = simulate(spec, lay, out, a.threads)
    (out / "sparams.json").write_text(json.dumps(res))
    s11, s21 = db(res["s11_re"], res["s11_im"]), db(res["s21_re"], res["s21_im"])
    f = np.asarray(res["f_hz"])
    i = int(np.argmax(s21))
    print(f"simulated in {res['stats']['wall_s']} s, {res['stats']['cells']} cells; "
          f"max |S21| {s21[i]:.2f} dB at {f[i] / 1e9:.3f} GHz; |S11| there {s11[i]:.2f} dB")
    with open(out / "sparams.csv", "w") as fh:
        fh.write("f_hz,s11_db,s21_db\n")
        for k in range(len(f)):
            fh.write(f"{f[k]:.6e},{s11[k]:.4f},{s21[k]:.4f}\n")
    print(f"wrote {out / 'sparams.json'} and {out / 'sparams.csv'}")


if __name__ == "__main__":
    main()
