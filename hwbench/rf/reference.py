"""Textbook synthesis of the reference layouts (generator only; never shipped to the agent or the grader box).

- Microstrip single line: Hammerstad-Jensen (zero thickness).
- Edge-coupled microstrip: Garg-Bahl even/odd capacitance model (Gupta, Garg, Bahl, Bhartia, Microstrip Lines
  and Slotlines), inverted numerically for (W, s) from (Z0e, Z0o).
- Coupled-line bandpass: Pozar, Microwave Engineering, sec. 8.8 (J-inverters from Chebyshev prototypes).
- Stepped-impedance lowpass: Pozar sec. 8.6.
All geometry is snapped to the task grid and returned in grid units.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.optimize import brentq, least_squares
from scipy.special import ellipk

C0 = 299792458.0
EPS0 = 8.8541878128e-12
ETA0 = 376.730313668


def ms_line(w, h, er):
    """(Z0, eps_eff) of a zero-thickness microstrip, Hammerstad-Jensen."""
    u = w / h
    a = 1 + math.log((u ** 4 + (u / 52) ** 2) / (u ** 4 + 0.432)) / 49 + math.log(1 + (u / 18.1) ** 3) / 18.7
    b = 0.564 * ((er - 0.9) / (er + 3)) ** 0.053
    ee = (er + 1) / 2 + (er - 1) / 2 * (1 + 10 / u) ** (-a * b)
    fu = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u) ** 0.7528))
    z_air = ETA0 / (2 * math.pi) * math.log(fu / u + math.sqrt(1 + (2 / u) ** 2))
    return z_air / math.sqrt(ee), ee


def ms_width(z0, h, er):
    return brentq(lambda w: ms_line(w, h, er)[0] - z0, 0.01 * h, 30 * h)


def _coupled_caps(w, s, h, er):
    z0, ee = ms_line(w, h, er)
    cp = EPS0 * er * w / h
    cf = math.sqrt(ee) / (2 * C0 * z0) - cp / 2
    A = math.exp(-0.1 * math.exp(2.33 - 2.53 * w / h))
    cf2 = cf * (er / ee) ** 0.25 / (1 + A * (h / s) * math.tanh(8 * s / h))
    k = (s / h) / (s / h + 2 * w / h)
    kp = math.sqrt(1 - k * k)
    cga = EPS0 * ellipk(kp * kp) / ellipk(k * k)
    cgd = EPS0 * er / math.pi * math.log(1 / math.tanh(math.pi * s / (4 * h))) + \
        0.65 * cf * (0.02 * math.sqrt(er) / (s / h) + 1 - er ** -2)
    return cp + cf + cf2, cp + cf + cga + cgd


def coupled(w, s, h, er):
    """(Z0e, Z0o, eps_e, eps_o) of a symmetric edge-coupled microstrip pair."""
    ce, co = _coupled_caps(w, s, h, er)
    ce1, co1 = _coupled_caps(w, s, h, 1.0)
    return (1 / (C0 * math.sqrt(ce * ce1)), 1 / (C0 * math.sqrt(co * co1)), ce / ce1, co / co1)


def coupled_synth(z0e, z0o, h, er):
    def res(v):
        w, s = math.exp(v[0]), math.exp(v[1])
        ze, zo, _, _ = coupled(w, s, h, er)
        return [math.log(ze / z0e), math.log(zo / z0o)]
    w0 = ms_width(math.sqrt(z0e * z0o), h, er)
    r = least_squares(res, [math.log(w0), math.log(0.5 * h)], bounds=([math.log(0.02 * h)] * 2, [math.log(20 * h)] * 2))
    return math.exp(r.x[0]), math.exp(r.x[1])


def open_end_dl(w, h, er):
    """Open-end length extension (Hammerstad)."""
    _, ee = ms_line(w, h, er)
    u = w / h
    return 0.412 * h * (ee + 0.3) * (u + 0.264) / ((ee - 0.258) * (u + 0.8))


def cheb_g(n, ripple_db):
    beta = math.log(1 / math.tanh(ripple_db / 17.37))
    gam = math.sinh(beta / (2 * n))
    a = [math.sin((2 * k - 1) * math.pi / (2 * n)) for k in range(1, n + 1)]
    b = [gam ** 2 + math.sin(k * math.pi / n) ** 2 for k in range(1, n + 1)]
    g = [2 * a[0] / gam]
    for k in range(2, n + 1):
        g.append(4 * a[k - 2] * a[k - 1] / (b[k - 2] * g[-1]))
    g.append(1.0 if n % 2 else 1 / math.tanh(beta / 4) ** 2)
    return g


def _q(x, grid):
    return int(round(x / grid))


def bandpass(spec_in: dict, grid: float) -> dict:
    """Edge-coupled half-wave bandpass. Returns rects (grid units), port rows, board size and stretch metadata."""
    sub = spec_in["substrate"]
    h, er = sub["h_mm"], sub["er"]
    n, fbw, f0, rip = spec_in["order"], spec_in["fbw"], spec_in["f0_hz"], spec_in["ripple_db"]
    g = cheb_g(n, rip)
    jz = [math.sqrt(math.pi * fbw / (2 * g[0]))]
    jz += [math.pi * fbw / (2 * math.sqrt(g[k - 1] * g[k])) for k in range(1, n)]
    jz += [math.sqrt(math.pi * fbw / (2 * g[n - 1] * g[n]))]
    secs = []
    for j in jz:
        ze, zo = 50 * (1 + j + j * j), 50 * (1 - j + j * j)
        w, s = coupled_synth(ze, zo, h, er)
        _, _, ee, eo = coupled(w, s, h, er)
        eavg = ((math.sqrt(ee) + math.sqrt(eo)) / 2) ** 2
        length = C0 / (4 * f0 * math.sqrt(eavg)) * 1e3 - open_end_dl(w, h, er)
        secs.append({"z0e": ze, "z0o": zo, "w": w, "s": s, "l": length,
                     "W": max(_q(w, grid), 2), "S": _q(s, grid), "Lq": _q(length, grid)})
    w50 = ms_width(50.0, h, er)
    W50 = max(_q(w50, grid), 2)
    stub = spec_in["feed_stub_cells"]
    # x positions of the section starts
    xs = [stub]
    for sc in secs:
        xs.append(xs[-1] + sc["Lq"])
    # line centres (half-cell units avoided: work with lower edges derived from centres)
    yc = [0.0]
    for sc in secs:
        yc.append(yc[-1] + sc["W"] + sc["S"])
    rects = []

    def strip(xa, xb, centre, width):
        lo = int(math.floor(centre - width / 2 + 1e-9))
        rects.append((xa, lo, xb, lo + width))

    # input feed and input coupled line (line index 0), sections k = 0..n: lines k (lower) and k+1 (upper)
    strip(0, xs[0], yc[0], W50)
    for k, sc in enumerate(secs):
        strip(xs[k], xs[k + 1], yc[k], sc["W"])        # lower line of section k
        strip(xs[k], xs[k + 1], yc[k + 1], sc["W"])    # upper line of section k
    x_end = xs[-1] + stub
    strip(xs[-1], x_end, yc[-1], W50)
    rects = _normalise(rects)
    return {"rects": rects, "secs": secs, "w50": w50, "W50": W50, "g": g, "xs": xs,
            "stretch_cols": [(xs[k] + xs[k + 1]) // 2 for k in range(len(secs))],
            "ports_y": [yc[0], yc[-1]]}


def lowpass(spec_in: dict, grid: float) -> dict:
    """Stepped-impedance lowpass (shunt-C first)."""
    sub = spec_in["substrate"]
    h, er = sub["h_mm"], sub["er"]
    n, fc, rip = spec_in["order"], spec_in["fc_hz"], spec_in["ripple_db"]
    g = cheb_g(n, rip)
    wl = ms_width(spec_in["z_low"], h, er)
    wh = max(ms_width(spec_in["z_high"], h, er), spec_in["min_width_mm"])
    zl, el = ms_line(wl, h, er)
    zh, eh = ms_line(wh, h, er)
    w50 = ms_width(50.0, h, er)
    W50 = max(_q(w50, grid), 2)
    secs = []
    for k in range(n):
        if k % 2 == 0:  # shunt C: low-impedance line, beta l = g Zl / Z0
            bl = g[k] * zl / 50.0
            length = bl / (2 * math.pi * fc * math.sqrt(el) / C0) * 1e3
            secs.append({"kind": "C", "w": wl, "z": zl, "l": length, "W": max(_q(wl, grid), 2), "Lq": max(_q(length, grid), 2)})
        else:           # series L: high-impedance line, beta l = g Z0 / Zh
            bl = g[k] * 50.0 / zh
            length = bl / (2 * math.pi * fc * math.sqrt(eh) / C0) * 1e3
            secs.append({"kind": "L", "w": wh, "z": zh, "l": length, "W": max(_q(wh, grid), 2), "Lq": max(_q(length, grid), 2)})
    stub = spec_in["feed_stub_cells"]
    xs = [stub]
    for sc in secs:
        xs.append(xs[-1] + sc["Lq"])
    rects = []
    yc = 0.0

    def strip(xa, xb, width):
        lo = int(math.floor(yc - width / 2 + 1e-9))
        rects.append((xa, lo, xb, lo + width))

    strip(0, xs[0], W50)
    for k, sc in enumerate(secs):
        strip(xs[k], xs[k + 1], sc["W"])
    strip(xs[-1], xs[-1] + stub, W50)
    rects = _normalise(rects)
    return {"rects": rects, "secs": secs, "w50": w50, "W50": W50, "g": g, "xs": xs,
            "stretch_cols": [(xs[k] + xs[k + 1]) // 2 for k in range(len(secs))], "ports_y": [yc, yc]}


def _normalise(rects):
    """Shift so the lowest metal edge is at y = 0."""
    ymin = min(r[1] for r in rects)
    return [(x0, y0 - ymin, x1, y1 - ymin) for x0, y0, x1, y1 in rects]


def place(ref: dict, margin_cells: int, extra_len_cells: int) -> dict:
    """Put the reference on a board: margin in y on both sides, extra feed length split over both ends."""
    rects = ref["rects"]
    ymax = max(r[3] for r in rects)
    xmax = max(r[2] for r in rects)
    ea, eb = extra_len_cells // 2, extra_len_cells - extra_len_cells // 2
    out = []
    for x0, y0, x1, y1 in rects:
        x0n = x0 + ea if x0 > 0 else 0
        x1n = x1 + ea + (eb if x1 == xmax else 0)
        out.append((x0n, y0 + margin_cells, x1n, y1 + margin_cells))
    nx, ny = xmax + extra_len_cells, ymax + 2 * margin_cells
    # ports: the feed rectangles touching x = 0 and x = nx
    p1 = next(r for r in out if r[0] == 0)
    p2 = next(r for r in out if r[2] == nx)
    return {"rects": out, "nx": nx, "ny": ny, "p1": (p1[1], p1[3]), "p2": (p2[1], p2[3]),
            "stretch_cols": [c + ea for c in ref["stretch_cols"]],
            "feed_cols": [(0, ref["xs"][0] + ea), (ref["xs"][-1] + ea, nx)]}


def raster(rects, nx, ny):
    r = np.zeros((nx, ny), dtype=bool)
    for x0, y0, x1, y1 in rects:
        r[x0:x1, y0:y1] = True
    return r
