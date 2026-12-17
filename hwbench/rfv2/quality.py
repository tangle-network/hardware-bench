"""Continuous mask-margin quality for v2 RF: the worst-case margin (in dB) to the S-parameter mask at nominal
conditions. Feasible iff every mask band has non-negative margin; reward is the clipped gap closed to Q_best.
"""
from __future__ import annotations

import math

import numpy as np

from ..rf import sim


def band_margins(spec: dict, sp: dict) -> list[tuple[str, float]]:
    f = np.asarray(sp["f_hz"])
    s11 = sim.db(sp["s11_re"], sp["s11_im"])
    s21 = sim.db(sp["s21_re"], sp["s21_im"])
    lim = spec["limits"]
    out = []
    pb = lim["passband"]
    m = (f >= pb["f1_hz"] - 1e-3) & (f <= pb["f2_hz"] + 1e-3)
    out.append(("passband_insertion_loss", float(np.min(s21[m] + pb["il_max_db"]))))
    out.append(("passband_return_loss", float(np.min(-s11[m] - pb["rl_min_db"]))))
    for sb in lim["stopbands"]:
        m = (f >= sb["f1_hz"] - 1e-3) & (f <= sb["f2_hz"] + 1e-3)
        out.append((f"stopband_{sb['name']}", float(np.min(-s21[m] - sb["rej_min_db"]))))
    return out


def quality(spec: dict, sp: dict) -> float:
    margins = band_margins(spec, sp)
    return round(min(v for _, v in margins), 9)


def gap_closed(q: float, q_ref: float, q_best: float) -> float:
    if not math.isfinite(q) or q < 0.0:
        return 0.0
    if q_best <= q_ref:
        return 1.0 if q >= q_ref else 0.0
    return round(min(1.0, max(0.0, (q - q_ref) / (q_best - q_ref))), 9)
