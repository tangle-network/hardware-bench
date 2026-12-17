#!/usr/bin/env python3
"""Resumable genetic-algorithm search for a best-known free-form RF layout (v2 RF family).

Seeded with the generator's textbook reference, mutates resonant-section lengths, coupled-line widths/gaps and
small copper blocks, and evaluates nominal mask margin Q (dB) with the v2 grader's openEMS run. Top layouts are
checked against the 4 substrate/etch corners and the 2x planar mesh refinement; Q_best is the best fully feasible Q.
Writes per-generation HWB-GEN, HWB-CHUNK and HWB-CKPT lines so a stopped run resumes with --resume <log>.

usage: python3 research/prototype/rf_search.py --instance <instance.json> --reference <ref_dir> --out <dir>
       [--pop 16] [--generations 24] [--workers 6] [--seed 1] [--resume <log>]
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import multiprocessing
import os
import pickle
import random
import shutil
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from hwbench.rf import generate as w1gen, reference, sim  # noqa: E402
from hwbench.rfv2 import grade, quality  # noqa: E402


def _init(spec, ref_rects, stretch_cols, feed_cols, ny):
    CTX.update(spec=spec, ref_rects=ref_rects, sc=stretch_cols, fc=feed_cols, ny=ny)


CTX = {}


def _repair(ras: np.ndarray) -> np.ndarray:
    """Remove isolated 1-cell features that violate the 2x2 minimum width/gap rules by majority smoothing."""
    out = ras.copy()
    for _ in range(2):
        p = np.pad(out, 1)
        cnt = sum(p[1 + dx:1 + dx + out.shape[0], 1 + dy:1 + dy + out.shape[1]]
                  for dx in (-1, 0, 1) for dy in (-1, 0, 1))
        out = (out & (cnt >= 3)) | (~out & (cnt >= 7))
    return out


def decode(code: np.ndarray) -> list | None:
    spec, ref_rects, sc, fc, ny = CTX["spec"], CTX["ref_rects"], CTX["sc"], CTX["fc"], CTX["ny"]
    g = spec["rules"]["grid_mm"]
    p1, p2 = spec["ports"]["p1"], spec["ports"]["p2"]
    placed = {"nx": int(round(spec["board"]["L_mm"] / spec["rules"]["grid_mm"])), "ny": ny,
              "rects": ref_rects,
              "p1": (int(round(p1["y_lo_mm"] / g)), int(round(p1["y_hi_mm"] / g))),
              "p2": (int(round(p2["y_lo_mm"] / g)), int(round(p2["y_hi_mm"] / g))),
              "stretch_cols": sc, "feed_cols": fc}
    # First gene: shift 1-3 resonant sections by +-1..2 cells (electrical tuning).
    n_shifts = int(round(code[0] * 2)) + 1
    cols = sorted(set(sc[int(code[1 + 2 * k] * len(sc))] for k in range(n_shifts)))
    signs = [1 if code[2 + 2 * k] > 0.5 else -1 for k in range(n_shifts)]
    rects = ref_rects
    for c, sg in zip(cols, signs):
        out = w1gen.stretched(placed, [c], sg)
        if out is not None:
            rects = out
    if len(code) <= 1 + 2 * n_shifts:
        return rects
    # Remaining genes: optional rectangular copper blocks/stubs on a coarse 2-cell grid.
    ras = np.zeros((placed["nx"], ny), dtype=bool)
    for x0, y0, x1, y1 in rects:
        ras[x0:x1, y0:y1] = True
    tail = code[1 + 2 * n_shifts:]
    for i in range(0, len(tail) - 3, 4):
        if tail[i] < 0.5:
            continue
        x0 = int(tail[i + 1] * (placed["nx"] // 2 - 4)) * 2
        y0 = int(tail[i + 2] * (ny // 2 - 4)) * 2
        w = 2 * (1 + int(tail[i + 3] * 4))
        ras[x0:x0 + w, y0:y0 + w] = True
    ras = _repair(ras)
    if not _raster_ok(spec, ras):
        return None
    return sim.merge(ras)


def _raster_ok(spec, ras) -> bool:
    d = Path(tempfile.mkdtemp(prefix="hwb-rfv2-rule-"))
    try:
        g = spec["rules"]["grid_mm"]
        (d / "layout.json").write_text(json.dumps({"units": "mm", "rects": [[r[0] * g, r[1] * g, r[2] * g, r[3] * g]
                                                                              for r in sim.merge(ras)]}))
        try:
            sim.load_layout(spec, d)
            return True
        except sim.LayoutError:
            return False
    finally:
        shutil.rmtree(d, ignore_errors=True)


def evaluate_one(code) -> dict:
    spec = CTX["spec"]
    work = Path(tempfile.mkdtemp(prefix="hwb-rfv2-search-"))
    try:
        rects = decode(np.asarray(code, float))
        if rects is None:
            return {"code": list(code), "q": None, "feasible": False, "reason": "layout-rule"}
        lay = {"raster": reference.raster(rects, int(round(spec["board"]["L_mm"] / spec["rules"]["grid_mm"])),
                                          int(round(spec["board"]["W_mm"] / spec["rules"]["grid_mm"]))),
               "rects": rects}
        checks, meas, _ = grade.evaluate(spec, lay, work / "d", work / "sim", corners=False, mesh=False)
        if not all(c["pass"] for c in checks):
            return {"code": list(code), "q": None, "feasible": False,
                    "reason": [c["name"] for c in checks if not c["pass"]][:2]}
        q_nom = meas["q_margin_db"]
        # Check corners + mesh on any candidate that beats the current reference quality.
        if q_nom > float(spec["q_ref"]):
            checks_f, meas_f, _ = grade.evaluate(spec, lay, work / "df", work / "simf", corners=True, mesh=True)
            if all(c["pass"] for c in checks_f):
                return {"code": list(code), "q": meas_f["q_margin_db"], "feasible": True, "rects": rects,
                        "q_nom": q_nom}
        return {"code": list(code), "q": q_nom, "feasible": False, "reason": "corner-or-mesh"}
    except Exception as exc:
        return {"code": list(code), "q": None, "feasible": False, "reason": f"{type(exc).__name__}: {str(exc)[:120]}"}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance", required=True)
    ap.add_argument("--reference", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pop", type=int, default=16)
    ap.add_argument("--generations", type=int, default=24)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--resume", default="")
    a = ap.parse_args()
    spec = json.loads(Path(a.instance).read_text())
    lay = json.loads((Path(a.reference) / "layout.json").read_text())
    g = spec["rules"]["grid_mm"]
    ref_rects = [tuple(int(round(v / g)) for v in r) for r in lay["rects"]]
    nx, ny = int(round(spec["board"]["L_mm"] / g)), int(round(spec["board"]["W_mm"] / g))
    ref_ras = reference.raster(ref_rects, nx, ny)
    # Infer uniform stretches from the reference raster for section-length mutations.
    sc = [i for i in range(2, nx - 2) if np.array_equal(ref_ras[i], ref_ras[i - 1]) and np.array_equal(ref_ras[i], ref_ras[i + 1])]
    sc = sc[:: max(1, len(sc) // 12)] or [nx // 2]
    fc = [(0, sc[0]), (sc[-1], nx)]
    n_genes = 1 + 2 * 3 + 4 * 6
    rng = np.random.default_rng(a.seed)
    py_rng = random.Random(a.seed)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    resume_state = None
    archive = []
    if a.resume:
        ckpt, chunks = None, []
        for line in open(a.resume, errors="replace"):
            if line.startswith("HWB-CKPT "):
                _, gen, blob = line.split(" ", 2)
                ckpt = (int(gen), blob.strip())
            elif line.startswith("HWB-CHUNK "):
                _, gen, blob = line.split(" ", 2)
                chunks.append((int(gen), blob.strip()))
        if ckpt is None:
            raise SystemExit(f"no HWB-CKPT in {a.resume}")
        resume_state = pickle.loads(gzip.decompress(base64.b64decode(ckpt[1])))
        for gen, blob in chunks:
            if gen <= ckpt[0]:
                archive.extend(json.loads(l) for l in gzip.decompress(base64.b64decode(blob)).decode().splitlines() if l.strip())

    ctx = multiprocessing.get_context("fork")
    pop = rng.random((a.pop, n_genes))
    pop[0, 0] = 0.0  # n_shifts = 1, small perturbations around the reference
    pop[0, 1:] = 0.5
    t0 = time.time()
    cpu0 = os.times()
    best = {"q": float(spec["q_ref"]), "rects": ref_rects, "generation": 0}
    with ProcessPoolExecutor(max_workers=a.workers, mp_context=ctx, initializer=_init,
                             initargs=(spec, ref_rects, sc, fc, ny)) as ex:
        for gen in range(resume_state["gen"] + 1 if resume_state else 0, a.generations):
            if resume_state and gen == resume_state["gen"]:
                recs = resume_state["recs"]
            else:
                recs = list(ex.map(evaluate_one, pop))
                archive.extend(recs)
                for r in recs:
                    if r.get("feasible") and r["q"] > best["q"]:
                        best = {"q": r["q"], "rects": r["rects"], "generation": gen}
                feas = [r["q"] for r in archive if r["q"] is not None]
                ct = os.times()
                core_s = round((ct.children_user - cpu0.children_user) + (ct.children_system - cpu0.children_system), 2)
                summ = {"instance": spec["id"], "g": gen, "evaluated": len(archive), "n_feasible": len(feas),
                        "best_q": round(best["q"], 6), "q_ref": spec["q_ref"], "core_seconds": core_s,
                        "wall_s": round(time.time() - t0, 1)}
                print("HWB-GEN " + json.dumps(summ), flush=True)
                chunk = base64.b64encode(gzip.compress("\n".join(json.dumps(r) for r in recs).encode(), 6)).decode()
                print(f"HWB-CHUNK {gen} {chunk}", flush=True)
                state = base64.b64encode(gzip.compress(pickle.dumps({"gen": gen, "recs": recs}, protocol=4), 6)).decode()
                print(f"HWB-CKPT {gen} {state}", flush=True)
            # Tournament selection + Gaussian mutation + elite preservation (seeded per generation so resume matches).
            gen_rng = np.random.default_rng(a.seed * 1000 + gen)
            gen_py = random.Random(a.seed * 1000 + gen)
            ranked = sorted([r for r in recs if r["q"] is not None], key=lambda r: -r["q"])
            elites = [np.array(r["code"], float) for r in ranked[:max(2, a.pop // 4)]]
            if not elites:
                elites = [pop[0]]
            nxt = [e.copy() for e in elites]
            while len(nxt) < a.pop:
                parent = gen_py.choice(elites)
                child = np.clip(parent + gen_rng.normal(0, 0.12, n_genes), 0, 0.999999)
                nxt.append(child)
            pop = np.array(nxt)
    ct = os.times()
    core_s = round((ct.children_user - cpu0.children_user) + (ct.children_system - cpu0.children_system), 2)
    budget = {"generations": a.generations, "pop": a.pop, "evaluations": len(archive),
              "core_seconds": core_s, "wall_seconds": round(time.time() - t0, 2), "workers": a.workers}
    result = {"q_best": best["q"], "rects": best["rects"], "search_budget": budget}
    (out / "best.json").write_text(json.dumps(result, indent=1) + "\n")
    print("HWB-DONE " + json.dumps({"instance": spec["id"], "q_best": best["q"], "evaluations": len(archive),
                                   "core_seconds": core_s, "wall_seconds": budget["wall_seconds"]}), flush=True)


if __name__ == "__main__":
    main()
