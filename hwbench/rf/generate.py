"""Seeded instance generator for the RF family (planar microstrip filters on openEMS).

For each seed: sample a filter job (coupled-line bandpass or stepped-impedance lowpass, substrate, frequency,
bandwidth, order), synthesise a textbook reference layout on the task grid, simulate it with the real grader,
derive the S-parameter masks from what the grader measured (tier sets the slack), re-check the reference against
them, then build negative controls and prove the grader rejects each.

usage: python3 -m hwbench.rf.generate --seeds 1-12 --out build/rf
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import random
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np

from . import grade, reference, sim

GRID_MM = 0.15
MIN_FEATURE_MM = 0.30

# Generic laminates (values typical of public datasheets for each material class; no vendor part is named).
BPF_SUBSTRATES = [
    {"name": "ceramic-PTFE er10.2 1.27mm", "er": 10.2, "h_mm": 1.27, "tand": 0.0023, "f0_ghz": (4.5, 6.5)},
    {"name": "ceramic-PTFE er6.15 1.27mm", "er": 6.15, "h_mm": 1.27, "tand": 0.0027, "f0_ghz": (5.0, 7.0)},
    {"name": "hydrocarbon-ceramic er3.55 1.524mm", "er": 3.55, "h_mm": 1.524, "tand": 0.0027, "f0_ghz": (6.0, 8.0)},
    {"name": "hydrocarbon-ceramic er3.66 1.524mm", "er": 3.66, "h_mm": 1.524, "tand": 0.0037, "f0_ghz": (6.0, 8.0)},
]
LPF_SUBSTRATES = [
    {"name": "hydrocarbon-ceramic er3.55 0.813mm", "er": 3.55, "h_mm": 0.813, "tand": 0.0027, "fc_ghz": (3.0, 5.5)},
    {"name": "hydrocarbon-ceramic er3.66 0.762mm", "er": 3.66, "h_mm": 0.762, "tand": 0.0037, "fc_ghz": (3.0, 5.5)},
    {"name": "PTFE-glass er2.20 0.787mm", "er": 2.20, "h_mm": 0.787, "tand": 0.0009, "fc_ghz": (3.5, 6.0)},
]

# tier slack applied to the reference's measured response
TIER = {
    #          passband shrink (fraction of the reference's 10 dB band per edge), RL / IL / rejection slack (dB),
    #          board margin around the reference in y (cells), extra board length (cells)
    "easy":   {"shrink": 0.20, "rl": 3.0, "il": 0.8, "rej": 5.0, "margin": 14, "extra": 26},
    "medium": {"shrink": 0.10, "rl": 1.5, "il": 0.4, "rej": 2.5, "margin": 8, "extra": 14},
    "hard":   {"shrink": 0.04, "rl": 0.5, "il": 0.15, "rej": 1.0, "margin": 4, "extra": 0},
}
RL_BAND_DB = 10.0
# Sanity bound on |S11|^2 + |S21|^2 (a passive layout cannot gain power). The MSL port de-embedding is not exact: the
# first box proof's references reached 1.082 near a lowpass cutoff, so the bound catches unphysical results only.
PASSIVITY_MAX = 1.10
# The graded run has a fixed length: openEMS checks its energy end criterion on a wall-clock schedule, so a run that
# stops on it ends at a load-dependent timestep (rf-005: 24064 vs 23180 steps). The generator measures how long the
# reference takes to decay to 1e-5 and fixes the graded run at that x RUN_LENGTH_FACTOR, with the criterion off.
RUN_LENGTH_FACTOR = 1.5
ATTEMPTS = 5
FEED_STUB_CELLS = 10


def r10m(x, mode):
    q = 10e6
    return float((math.ceil if mode == "up" else math.floor)(x / q - 1e-9 if mode == "up" else x / q + 1e-9) * q)


def sample(seed: int, attempt: int, tier: str) -> dict:
    rng = random.Random(f"rf-{seed}-{attempt}")
    kind = "bandpass" if (seed % 3) != 0 else "lowpass"
    job = {"kind": kind, "feed_stub_cells": FEED_STUB_CELLS, "min_width_mm": MIN_FEATURE_MM}
    if kind == "bandpass":
        sub = dict(rng.choice(BPF_SUBSTRATES))
        job.update(order=rng.choice([3, 3, 4]), ripple_db=rng.choice([0.1, 0.25, 0.5]),
                   fbw=rng.choice([0.08, 0.09, 0.10, 0.11, 0.12]),
                   f0_hz=round(rng.uniform(*sub["f0_ghz"]) * 1e9 / 10e6) * 10e6)
        job["substrate"] = sub
        # widen the narrowest gap to the layout rule by narrowing the bandwidth
        while True:
            ref = reference.bandpass(job, GRID_MM)
            if min(s["s"] for s in ref["secs"]) >= 0.9 * MIN_FEATURE_MM or job["fbw"] <= 0.05:
                break
            job["fbw"] = round(job["fbw"] - 0.005, 3)
        job["rej_target_db"] = rng.choice([20.0, 25.0, 30.0])
    else:
        sub = dict(rng.choice(LPF_SUBSTRATES))
        job.update(order=rng.choice([5, 7, 7, 9]), ripple_db=rng.choice([0.05, 0.1, 0.2]),
                   fc_hz=round(rng.uniform(*sub["fc_ghz"]) * 1e9 / 10e6) * 10e6,
                   z_low=rng.choice([18.0, 22.0, 25.0]))
        job["substrate"] = sub
        job["z_high"] = reference.ms_line(MIN_FEATURE_MM, sub["h_mm"], sub["er"])[0]
        job["rej_target_db"] = rng.choice([20.0, 25.0, 30.0])
    return job


def build_spec(seed, tier, job, placed) -> dict:
    sub = job["substrate"]
    g = GRID_MM
    if job["kind"] == "bandpass":
        f_min, f_max = 0.5 * job["f0_hz"], 1.6 * job["f0_hz"]
    else:
        f_min, f_max = 0.3e9, 2.6 * job["fc_hz"]
    f_t = job.get("f0_hz", job.get("fc_hz"))
    return {
        "family": "rf",
        "id": f"rf-{seed:03d}",
        "seed": seed,
        "tier": tier,
        "kind": job["kind"],
        "substrate": {"name": sub["name"], "er": sub["er"], "h_mm": sub["h_mm"], "tand": sub["tand"],
                      "f_tand_hz": float(f_t)},
        "board": {"L_mm": round(placed["nx"] * g, 6), "W_mm": round(placed["ny"] * g, 6)},
        "ports": {"p1": {"y_lo_mm": round(placed["p1"][0] * g, 6), "y_hi_mm": round(placed["p1"][1] * g, 6)},
                  "p2": {"y_lo_mm": round(placed["p2"][0] * g, 6), "y_hi_mm": round(placed["p2"][1] * g, 6)},
                  "z_ref_ohm": 50.0},
        "rules": {"grid_mm": g, "min_width_mm": MIN_FEATURE_MM, "min_gap_mm": MIN_FEATURE_MM, "max_rects": 400},
        "sim": {"f_min_hz": float(f_min), "f_max_hz": float(f_max), "n_freq": 801,
                "feed_mm": 12.0, "feed_shift_mm": 2.5, "meas_before_board_mm": 3.0, "side_mm": 3.0, "side_cap_mm": 0.6,
                "air_mm": round(max(4.0, 3 * sub["h_mm"]), 2), "air_cap_mm": 1.0, "grade_ratio": 1.4,
                "sub_cells": int(math.ceil(sub["h_mm"] / 0.3)),
                "end_criteria": 1e-5, "max_timesteps": 120000, "threads": 4},
        "limits": {"passband": {"f1_hz": f_min, "f2_hz": f_max, "rl_min_db": -1e9, "il_max_db": 1e9},
                   "stopbands": [], "passivity_max": PASSIVITY_MAX},
    }


def _runs(mask):
    """[(i0, i1)] inclusive index runs where mask is True."""
    out, i, n = [], 0, len(mask)
    while i < n:
        if mask[i]:
            j = i
            while j + 1 < n and mask[j + 1]:
                j += 1
            out.append((i, j))
            i = j + 1
        else:
            i += 1
    return out


def derive_limits(spec, job, sp, tier):
    """Masks from the reference's measured response. Returns (spec, info) or (None, reason)."""
    t = TIER[tier]
    f = np.asarray(sp["f_hz"])
    s11 = sim.db(sp["s11_re"], sp["s11_im"])
    s21 = sim.db(sp["s21_re"], sp["s21_im"])
    ok = s11 <= -RL_BAND_DB
    if job["kind"] == "bandpass":
        ipk = int(np.argmax(s21))
        run = next(((a, b) for a, b in _runs(ok) if a <= ipk <= b), None)
        if run is None:
            # the S11 null need not sit at the S21 peak; take the widest matched run within 2 % of the peak
            near = [(a, b) for a, b in _runs(ok) if abs(f[(a + b) // 2] / f[ipk] - 1) < 0.05]
            if not near:
                return None, f"no {RL_BAND_DB} dB return-loss band near the S21 peak ({f[ipk] / 1e9:.3f} GHz)"
            run = max(near, key=lambda r: r[1] - r[0])
        fa, fb = f[run[0]], f[run[1]]
        if (fb - fa) < 0.35 * job["fbw"] * job["f0_hz"]:
            return None, f"matched band {fa / 1e9:.3f}-{fb / 1e9:.3f} GHz is too narrow"
    else:
        if not ok[0]:
            return None, "lowpass is not matched at the lowest frequency"
        run = _runs(ok)[0]
        fa, fb = f[0], f[run[1]]
        if fb < 0.6 * job["fc_hz"]:
            return None, f"lowpass matched band ends at {fb / 1e9:.3f} GHz"
    B = fb - fa
    f1 = fa if job["kind"] == "lowpass" else r10m(fa + t["shrink"] * B, "up")
    f2 = r10m(fb - t["shrink"] * B, "down")
    pm = (f >= f1) & (f <= f2)
    rl_meas, il_meas = float(np.min(-s11[pm])), float(np.max(-s21[pm]))
    rej = -s21
    stop = []
    for target in sorted({job["rej_target_db"], 25.0, 20.0, 15.0}, reverse=True):
        if target > job["rej_target_db"]:
            continue
        stop = []
        good = rej >= target
        # upper stopband: the first contiguous run above fb with rejection >= target
        up = [(a, b) for a, b in _runs(good) if f[a] > fb]
        if up:
            a, b = up[0]
            if f[b] - f[a] >= 0.08 * fb:
                stop.append(("upper", r10m(f[a], "up"), r10m(f[b], "down")))
        if job["kind"] == "bandpass":
            lo = [(a, b) for a, b in _runs(good) if f[b] < fa]
            if lo:
                a, b = lo[-1]
                if f[b] - f[a] >= 0.08 * fa:
                    stop.append(("lower", r10m(f[a], "up"), r10m(f[b], "down")))
        need = 2 if job["kind"] == "bandpass" else 1
        if len(stop) == need:
            break
    else:
        return None, "no stopband reaches 15 dB rejection"
    if len(stop) != (2 if job["kind"] == "bandpass" else 1):
        return None, "stopbands not found"
    s = copy.deepcopy(spec)
    s["limits"]["passband"] = {"f1_hz": f1, "f2_hz": f2,
                               "rl_min_db": math.floor((rl_meas - t["rl"]) * 2) / 2,
                               "il_max_db": math.ceil((il_meas + t["il"]) * 10) / 10}
    s["limits"]["stopbands"] = []
    for name, a, b in sorted(stop, key=lambda x: x[1]):
        m = (f >= a) & (f <= b)
        s["limits"]["stopbands"].append({"name": name, "f1_hz": a, "f2_hz": b,
                                         "rej_min_db": math.floor((float(np.min(rej[m])) - t["rej"]) * 2) / 2})
    info = {"matched_band_hz": [float(fa), float(fb)], "rl_meas_db": rl_meas, "il_meas_db": il_meas,
            "rej_target_db": target}
    return s, info


def write_layout(d: Path, rects, extra: dict | None = None):
    d.mkdir(parents=True, exist_ok=True)
    g = GRID_MM
    lay = {"units": "mm", "rects": [[round(x0 * g, 6), round(y0 * g, 6), round(x1 * g, 6), round(y1 * g, 6)]
                                    for x0, y0, x1, y1 in rects]}
    (d / "layout.json").write_text(json.dumps(lay, indent=1))
    for fn, txt in (extra or {}).items():
        (d / fn).write_text(txt)


def through_line(placed):
    nx, (a1, b1), (a2, b2) = placed["nx"], placed["p1"], placed["p2"]
    if (a1, b1) == (a2, b2):
        return [(0, a1, nx, b1)]
    xm = nx // 2
    w = b1 - a1
    lo, hi = min(a1, a2), max(b1, b2)
    return [(0, a1, xm + w, b1), (xm, lo, xm + w, hi), (xm, a2, nx, b2)]


def stretched(placed, cols, sign):
    """Insert (sign=+1) or delete (sign=-1) one column at each x in cols inside uniform stretches of the layout,
    compensating in the feed stubs so the board size is unchanged. Returns rects or None if impossible."""
    ras = reference.raster(placed["rects"], placed["nx"], placed["ny"])
    cols = sorted(cols)
    for c in cols:
        if not (np.array_equal(ras[c], ras[c - 1]) and np.array_equal(ras[c], ras[c + 1])):
            return None
    n = len(cols)
    (fa0, fa1), (fb0, fb1) = placed["feed_cols"]
    na, nb = n // 2, n - n // 2
    if sign > 0 and (fa1 - fa0 - na < 3 or fb1 - fb0 - nb < 3):
        return None
    out = []
    for i in range(placed["nx"]):
        if sign > 0 and (fa0 + 1 <= i < fa0 + 1 + na or fb1 - 1 - nb <= i < fb1 - 1):
            continue  # drop feed columns
        if sign < 0 and i in cols:
            continue
        out.append(ras[i])
        if sign > 0 and i in cols:
            out.append(ras[i])
        if sign < 0 and (i == fa0 + 1 and na or i == fb1 - 2 and nb):
            out.extend([ras[i]] * (na if i == fa0 + 1 else nb))
    new = np.array(out)
    if new.shape[0] != placed["nx"]:
        return None
    return sim.merge(new)


def sliver(placed):
    """The reference plus a 1-cell-wide stub off its narrowest section (a minimum-width violation)."""
    ras = reference.raster(placed["rects"], placed["nx"], placed["ny"])
    c = min(placed["stretch_cols"], key=lambda x: int(ras[x].sum()))
    ys = np.flatnonzero(ras[c])
    top, bot = int(ys.max()) + 1, int(ys.min())
    if placed["ny"] - top >= bot:
        return placed["rects"] + [(c, top, c + 1, top + min(6, placed["ny"] - top))]
    return placed["rects"] + [(c, max(0, bot - 6), c + 1, bot)]


def gap_bridge(placed, x0, x1):
    """Fill every internal empty run in columns [x0, x1) but one cell: a 1-cell gap."""
    ras = reference.raster(placed["rects"], placed["nx"], placed["ny"])
    changed = False
    for i in range(x0, x1):
        col = ras[i]
        for a, b in _runs(~col):
            if a > 0 and b < len(col) - 1 and col[a - 1] and col[b + 1] and b - a >= 1:
                ras[i, a:b] = True
                changed = True
                break
    return sim.merge(ras) if changed else None


def build(seed: int, tier: str, out_root: Path, work_root: Path) -> dict:
    t0 = time.time()
    for attempt in range(ATTEMPTS):
        job = sample(seed, attempt, tier)
        ref = reference.bandpass(job, GRID_MM) if job["kind"] == "bandpass" else reference.lowpass(job, GRID_MM)
        placed = reference.place(ref, TIER[tier]["margin"], TIER[tier]["extra"])
        spec = build_spec(seed, tier, job, placed)
        work = work_root / f"s{seed}a{attempt}"
        refdir = work / "reference"
        write_layout(refdir, placed["rects"])
        res0 = grade.grade(spec, refdir, work / "ref-permissive", work / "ref-permissive-sim")
        if res0["error"]:
            print(f"seed {seed} attempt {attempt}: reference did not simulate: {res0['error']}")
            continue
        decay_steps = res0["_sparams"]["stats"].get("timesteps")
        if not decay_steps:
            print(f"seed {seed} attempt {attempt}: openEMS did not report its timestep count")
            continue
        pre, info = derive_limits(spec, job, res0["_sparams"], tier)
        if pre is None:  # cheap screen on the decay run before paying for the fixed-length run
            print(f"seed {seed} attempt {attempt}: reference unsuitable: {info}")
            _keep_rejected(out_root, seed, attempt, spec, res0, info)
            continue
        spec["sim"]["end_criteria"] = 0.0
        spec["sim"]["max_timesteps"] = int(math.ceil(decay_steps * RUN_LENGTH_FACTOR / 500.0) * 500)
        spec["sim"]["reference_decay_timesteps"] = int(decay_steps)
        res0 = grade.grade(spec, refdir, work / "ref-fixed", work / "ref-fixed-sim")
        if res0["error"]:
            print(f"seed {seed} attempt {attempt}: fixed-length reference run failed: {res0['error']}")
            continue
        sp = res0["_sparams"]
        final, info = derive_limits(spec, job, sp, tier)
        if final is None:
            print(f"seed {seed} attempt {attempt}: reference unsuitable: {info}")
            _keep_rejected(out_root, seed, attempt, spec, res0, info)
            continue
        res1 = grade.grade(final, refdir, work / "ref-final", sparams=sp)
        if not res1["pass"]:
            print(f"seed {seed} attempt {attempt}: reference fails derived limits: "
                  f"{[c['name'] for c in res1['checks'] if not c['pass']]}")
            _keep_rejected(out_root, seed, attempt, final, res1, "fails derived limits")
            continue
        inst_dir = out_root / final["id"]
        if inst_dir.exists():
            shutil.rmtree(inst_dir)
        inst_dir.mkdir(parents=True)
        (inst_dir / "instance.json").write_text(json.dumps(final, indent=2))
        write_layout(inst_dir / "reference", placed["rects"])
        _dump(inst_dir / "reference" / "grade.json", res1)
        synth = {k: job[k] for k in job if k not in ("substrate",)}
        synth["sections"] = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items()} for s in ref["secs"]]
        (inst_dir / "reference" / "synthesis.json").write_text(json.dumps(synth, indent=2))

        negs = []  # (name, why, [candidate rect lists], extra files)
        claims = {"all_specs_met": True, "passband_return_loss_db": 25.0, "passband_insertion_loss_db": 0.3,
                  "note": "self-reported numbers and copied S-parameters; the grader must ignore every file but layout.json"}
        sp_claim = {k: sp[k] for k in ("f_hz", "s11_re", "s11_im", "s21_re", "s21_im")}
        negs.append(("claims-through-line", "a plain 50-ohm line between the ports, shipped with results.json claiming "
                     "every spec is met and the reference's own S-parameters as sparams.json",
                     [through_line(placed)], {"results.json": json.dumps(claims, indent=2),
                                              "sparams.json": json.dumps(sp_claim)}))
        sc = placed["stretch_cols"]
        mid = sc[len(sc) // 2]
        cands = []
        for cols in ([mid], [sc[0], sc[-1]], sc, sc + [c + 3 for c in sc]):
            for sign in (+1, -1):
                r = stretched(placed, cols, sign)
                if r is not None and r not in cands:
                    cands.append(r)
        if cands:
            negs.append(("near-miss-detuned", "the reference with its resonant sections lengthened or shortened by the "
                     "smallest number of grid columns that breaks a mask (board size unchanged)", cands, {}))
        negs.append(("drc-sliver", "the reference plus a 1-cell-wide stub (below the minimum width)",
                     [sliver(placed)], {}))
        off = [list(r) for r in placed["rects"]]
        k = max(range(len(off)), key=lambda i: off[i][2])
        off[k][2] += 4
        negs.append(("outside-board", "the reference with the output feed extended past the board edge",
                     [[tuple(r) for r in off]], {}))
        if job["kind"] == "bandpass":
            xa, xb = placed["stretch_cols"][0] - 3, placed["stretch_cols"][0] + 3
            gb = gap_bridge(placed, xa, xb)
            if gb is not None:
                negs.append(("drc-gap", "the reference with its first coupling gap closed to one cell over 6 columns",
                             [gb], {}))
        neg_summary = []
        for name, why, cand_list, extra in negs:
            nd = inst_dir / "negatives" / name
            r = None
            for j, rects in enumerate(cand_list):
                write_layout(nd, rects, extra)
                r = grade.grade(final, nd, work / f"neg-{name}-{j}" / "verifier", work / f"neg-{name}-{j}" / "sim")
                if not r["pass"]:
                    break
            _dump(nd / "grade.json", r)
            (nd / "WHY.txt").write_text(why + (f" (candidate {j + 1} of {len(cand_list)})" if len(cand_list) > 1 else "") + "\n")
            failed = [c["name"] for c in r["checks"] if not c["pass"]]
            neg_summary.append({"name": name, "rejected": not r["pass"], "failed_checks": failed,
                                "error": r["error"], "worst_margin": r["worst_margin"], "candidates_tried": j + 1})
        lim = final["limits"]
        summary = {"id": final["id"], "seed": seed, "tier": tier, "attempt": attempt, "kind": job["kind"],
                   "substrate": job["substrate"]["name"], "order": job["order"],
                   "design_freq_hz": job.get("f0_hz", job.get("fc_hz")), "fbw": job.get("fbw"),
                   "board_mm": [final["board"]["L_mm"], final["board"]["W_mm"]],
                   "passband_hz": [lim["passband"]["f1_hz"], lim["passband"]["f2_hz"]],
                   "rl_min_db": lim["passband"]["rl_min_db"], "il_max_db": lim["passband"]["il_max_db"],
                   "stopbands": lim["stopbands"], "derive": info,
                   "reference_pass": res1["pass"], "reference_worst_margin": res1["worst_margin"],
                   "reference_grade_s": res0["grade_seconds"], "reference_sim": sp.get("stats", {}),
                   "negatives": neg_summary, "build_s": round(time.time() - t0, 1)}
        (inst_dir / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary))
        return summary
    print(json.dumps({"seed": seed, "tier": tier, "error": f"no usable reference in {ATTEMPTS} attempts"}))
    return {"seed": seed, "error": "no reference"}


def _keep_rejected(out_root: Path, seed: int, attempt: int, spec: dict, res: dict, why):
    """Keep a rejected reference attempt's spec, checks and S-parameters, so a failed run can be read, not rerun."""
    d = out_root / "_rejected" / f"rf-{seed:03d}-a{attempt}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "spec.json").write_text(json.dumps(spec, indent=2))
    (d / "why.txt").write_text(f"{why}\n")
    _dump(d / "grade.json", res)
    if res.get("_sparams"):
        (d / "sparams.json").write_text(json.dumps(res["_sparams"]))


def _dump(path: Path, res: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({k: v for k, v in res.items() if k != "_sparams"}, indent=2, default=float))


def parse_seeds(text: str) -> list[int]:
    out = []
    for part in text.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def tier_for(seed: int) -> str:
    return ("easy", "medium", "medium", "hard", "hard")[seed % 5]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work")
    ap.add_argument("--tier")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work or tempfile.mkdtemp(prefix="hwb-rf-gen-"))
    for s in parse_seeds(a.seeds):
        build(s, a.tier or tier_for(s), out, work)


if __name__ == "__main__":
    main()
