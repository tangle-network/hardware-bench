"""Seeded instance generator for the thermal family (conduction-cooled card heat frame).

For each seed: sample a card (outline, laminate, clamped edges, components, keep-outs, frame stock and mass
budget), optimize a reference frame layout, grade it with the real grader at relative powers, then set the
component powers so the reference meets every case-temperature limit with the tier's slack (the problem is
linear in power), re-grade to prove the reference passes, and build negative controls that must fail.

usage: python3 -m hwbench.thermal.generate --seeds 1-12 --out build/thermal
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

from . import grade, reference, solve

# Calibrated 2026-12-16 on the hard probe cells: at 0.35/0.15/0.05, Claude Code + Opus 5.5 and Codex + gpt-6.3-astra
# passed medium thermal-001 and hard thermal-009 in 2-8 min, clearing the hard limit by under 1 % (worst margins 0.0017
# and 0.0065). Medium now takes the old hard headroom and hard asks for 2 % of the optimized reference.
TIER_SLACK = {"easy": 0.15, "medium": 0.05, "hard": 0.02}
REF_MASS_USE = 0.99
BOARDS = [(160, 100), (160, 100), (150, 100), (170, 110), (180, 110), (160, 120)]
LAMINATE_K = [15.0, 20.0, 25.0, 30.0]
LAMINATE_T = [1.6, 2.0, 2.4]
FRAMES = {"Al 6061-T6": (167.0, 2.70, [2.0, 2.5, 3.0]), "Cu C110": (388.0, 8.94, [1.0, 1.5, 2.0])}
BIG = [("FPGA", (27, 35), (8.0, 15.0), [95, 100]), ("SoC", (19, 25), (5.0, 9.0), [100, 105]),
       ("GPU", (30, 37), (10.0, 18.0), [95, 100])]
SMALL = [("DCDC", (12, 20), (10, 15), (2.0, 5.0), [115, 120]), ("DDR", (10, 14), (12, 15), (0.6, 1.5), [85, 90]),
         ("PHY", (8, 12), (8, 12), (0.8, 2.0), [100, 105]), ("CPLD", (10, 14), (10, 14), (0.5, 1.2), [95, 100]),
         ("LDO", (5, 8), (5, 8), (0.4, 1.2), [125])]


def _clear(r, others, gap):
    return all(r["x1"] + gap <= o["x0"] or o["x1"] + gap <= r["x0"] or r["y1"] + gap <= o["y0"] or o["y1"] + gap <= r["y0"]
               for o in others)


def _place(rng, W, H, w, h, xmin, others, gap=3, edge=4, tries=4000):
    for _ in range(tries):
        x0 = rng.randint(max(edge, xmin), W - edge - w)
        y0 = rng.randint(edge, H - edge - h)
        r = {"x0": x0, "y0": y0, "x1": x0 + w, "y1": y0 + h}
        if _clear(r, others, gap):
            return r
    return None


def sample_spec(seed: int, tier: str):
    rng = random.Random(f"thermal-{seed}")
    W, H = rng.choice(BOARDS)
    conn = rng.choice([0, 10, 12, 14])
    keepouts = []
    if conn:
        keepouts.append({"name": "backplane_connector", "x0": 0, "y0": 0, "x1": conn, "y1": H})
    n_small = {"easy": (2, 3), "medium": (3, 4), "hard": (4, 5)}[tier]
    comps = []
    kind, (s0, s1), (p0, p1), ratings = rng.choice(BIG)
    side = rng.randint(s0, s1)
    big = _place(rng, W, H, side, side, conn + 3, [], edge=12)
    if big is None:
        return None
    comps.append({"name": f"{kind}_U1", **big, "power_rel": round(rng.uniform(p0, p1), 2), "rating": rng.choice(ratings)})
    for k in range(rng.randint(*n_small)):
        kind, (w0, w1), (h0, h1), (p0, p1), ratings = rng.choice(SMALL)
        w, h = rng.randint(w0, w1), rng.randint(h0, h1)
        if rng.random() < 0.5:
            w, h = h, w
        r = _place(rng, W, H, w, h, conn + 3, comps)
        if r is None:
            return None
        comps.append({"name": f"{kind}_U{k + 2}", **r, "power_rel": round(rng.uniform(p0, p1), 2), "rating": rng.choice(ratings)})
    n_ko = {"easy": (1, 2), "medium": (1, 3), "hard": (2, 3)}[tier]
    for k in range(rng.randint(*n_ko)):
        w, h = rng.randint(8, 25), rng.randint(6, 20)
        r = _place(rng, W, H, w, h, conn + 3, comps + keepouts, gap=3, edge=0)
        if r is None:
            return None
        keepouts.append({"name": rng.choice(["tall_capacitor", "mezzanine_connector", "test_header", "crystal"]) + f"_{k + 1}", **r})
    # wedge-lock clamped segments on the long edges
    mode = rng.choice(["both", "both", "both", "partial", "single"])
    def seg():
        return conn + rng.randint(2, 6), W - rng.randint(3, 8)
    clamps = []
    b0, b1 = seg()
    clamps.append({"edge": "bottom", "x0": b0, "x1": b1})
    if mode == "both":
        t0, t1 = seg()
        clamps.append({"edge": "top", "x0": t0, "x1": t1})
    elif mode == "partial":
        span = int((W - conn) * rng.uniform(0.35, 0.55))
        t0 = rng.randint(conn + 2, W - 3 - span)
        clamps.append({"edge": "top", "x0": t0, "x1": t0 + span})
    if rng.random() < 0.5:  # mirror the card so the single or partial clamp can sit on either edge
        for c in clamps:
            c["edge"] = "top" if c["edge"] == "bottom" else "bottom"
    for c in clamps:
        c["h_w_mk"] = float(rng.choice([25, 30, 35, 40, 50, 60]))
    fname = rng.choice(sorted(FRAMES))
    fk, frho, fts = FRAMES[fname]
    wall = float(rng.choice([55, 60, 65, 70]))
    free_area = W * H - sum((k["x1"] - k["x0"]) * (k["y1"] - k["y0"]) for k in keepouts)
    frac = rng.uniform(0.25, 0.40)
    ft = rng.choice(fts)
    mass_max = math.floor(frac * free_area * ft * frho / 1000.0 * 10) / 10
    spec = {
        "family": "thermal", "seed": seed, "tier": tier,
        "board": {"w_mm": W, "h_mm": H, "k_w_mk": rng.choice(LAMINATE_K), "t_mm": rng.choice(LAMINATE_T)},
        "frame": {"material": fname, "k_w_mk": fk, "density_g_cm3": frho, "t_mm": ft},
        "wall_temp_c": wall,
        "clamps": clamps,
        "components": comps,
        "keepouts": keepouts,
        "frame_mass_max_g": mass_max,
        "mesh": {"size_max_mm": 1.0, "algorithm": 6},
    }
    return spec


def _instance(spec: dict, powers, permissive: bool) -> dict:
    inst = copy.deepcopy(spec)
    for c, p in zip(inst["components"], powers):
        c["power_w"] = float(p)
        c["t_case_max_c"] = 1e6 if permissive else float(c["rating"])
        c.pop("power_rel", None)
        c.pop("rating", None)
    return inst


def _grade(inst, polys, work: Path, tag: str, extra: dict | None = None):
    d = work / tag / "design"
    d.mkdir(parents=True, exist_ok=True)
    (d / "frame.json").write_text(json.dumps({"polygons": polys}))
    for fn, txt in (extra or {}).items():
        (d / fn).write_text(txt)
    return grade.grade(inst, d, work / tag / "verifier", work / tag / "sim"), d


def _floor3(x: float) -> float:
    """Round down to 3 significant figures (keeps the tier slack within about 1 %)."""
    if x <= 0:
        return 0.0
    e = math.floor(math.log10(x)) - 2
    return math.floor(x / 10 ** e) * 10 ** e


def build(seed: int, tier: str, out_root: Path, work_root: Path) -> dict:
    t0 = time.time()
    for attempt in range(8):
        spec = sample_spec(seed * 100 + attempt, tier)
        if spec is None:
            continue
        spec["seed"] = seed
        spec["id"] = f"thermal-{seed:03d}"
        work = work_root / f"s{seed}a{attempt}"
        gb, gf = solve.sheet_conductance(spec)
        plate = reference.Plate(spec)
        rel = np.array([c["power_rel"] for c in spec["components"]])
        allowed = np.array([c["rating"] - spec["wall_temp_c"] for c in spec["components"]], dtype=float)
        f = spec["frame"]
        budget_area = spec["frame_mass_max_g"] * 1000.0 / (f["t_mm"] * f["density_g_cm3"])
        # the reference keeps REF_MASS_USE of the budget, so its mass check has a visible margin too
        n_cells = int(math.floor(REF_MASS_USE * budget_area / plate.a ** 2))
        t_opt = time.time()
        # two aggregation exponents; keep the layout whose binary cut is cooler in the plate model
        best = None
        for pn in (8.0, 16.0):
            d = reference.optimize(plate, gb, gf, rel, allowed, n_cells, pnorm=pn)
            c = reference.top_cells(plate, d, n_cells)
            ratio = float(np.max(plate.rises(c, gb, gf, rel) / allowed))
            if best is None or ratio < best[0]:
                best = (ratio, d, c)
        _, dens, cells = best
        polys = reference.rectangles(plate, cells)
        t_opt = time.time() - t_opt
        # 1) grade at relative powers with no temperature limit: measure each rise
        res0, _ = _grade(_instance(spec, rel, True), polys, work, "ref-permissive")
        if res0["error"] or not all(c["pass"] for c in res0["checks"] if not c["name"].startswith("case_rise_")):
            print(f"seed {seed} attempt {attempt}: reference fails a rule: {res0['error'] or [c for c in res0['checks'] if not c['pass']]}")
            continue
        rise = np.array([c["value"] for c in res0["checks"] if c["name"].startswith("case_rise_")])
        s = float(np.max(rise / allowed))
        alpha = 1.0 / (s * (1.0 + TIER_SLACK[tier]))
        powers = [_floor3(alpha * p) for p in rel]
        final = _instance(spec, powers, False)
        res1, _ = _grade(final, polys, work, "ref-final")
        if not res1["pass"]:
            print(f"seed {seed}: reference fails derived limits: {[c['name'] for c in res1['checks'] if not c['pass']]}")
            continue
        inst_dir = out_root / final["id"]
        if inst_dir.exists():
            shutil.rmtree(inst_dir)
        (inst_dir / "reference").mkdir(parents=True)
        (inst_dir / "instance.json").write_text(json.dumps(final, indent=2))
        (inst_dir / "reference" / "frame.json").write_text(json.dumps({"polygons": polys}))
        (inst_dir / "reference" / "grade.json").write_text(json.dumps(res1, indent=2, default=float))
        negs = negatives(final, plate, dens, n_cells, polys, res1, gb, gf, work)
        neg_summary = []
        for name, why, cands, extra in negs:
            nd = inst_dir / "negatives" / name
            nd.mkdir(parents=True)
            for fn, txt in extra.items():
                (nd / fn).write_text(txt)
            for k, cp in enumerate(cands):
                (nd / "frame.json").write_text(json.dumps({"polygons": cp}))
                r = grade.grade(final, nd, work / f"neg-{name}-{k}" / "verifier", work / f"neg-{name}-{k}" / "sim")
                if not r["pass"]:
                    break
            (nd / "grade.json").write_text(json.dumps(r, indent=2, default=float))
            (nd / "WHY.txt").write_text(why + "\n")
            neg_summary.append({"name": name, "rejected": not r["pass"], "worst_margin": r["worst_margin"],
                                "failed_checks": [c["name"] for c in r["checks"] if not c["pass"]], "error": r["error"]})
        # difficulty probe: the quick textbook layout (not a negative control; it may pass on easy tiers)
        rb, _ = _grade(final, reference.bars(final, plate, budget_area), work, "baseline-bars")
        summary = {"id": final["id"], "seed": seed, "tier": tier, "attempt": attempt,
                   "board": [final["board"]["w_mm"], final["board"]["h_mm"]], "frame": final["frame"]["material"],
                   "components": len(final["components"]), "keepouts": len(final["keepouts"]),
                   "clamps": [[c["edge"], c["x0"], c["x1"]] for c in final["clamps"]],
                   "total_power_w": round(sum(powers), 2),
                   "reference_pass": res1["pass"], "reference_worst_margin": res1["worst_margin"],
                   "reference_grade_s": res1["grade_seconds"], "reference_polygons": len(polys),
                   "reference_optimize_s": round(t_opt, 1),
                   "reference_mesh_nodes": res1["measured"]["mesh"]["nodes"],
                   "baseline_bars": {"pass": rb["pass"], "worst_margin": rb["worst_margin"],
                                     "failed_checks": [c["name"] for c in rb["checks"] if not c["pass"]], "error": rb["error"]},
                   "negatives": neg_summary, "build_s": round(time.time() - t0, 1)}
        (inst_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps(summary))
        return summary
    print(json.dumps({"seed": seed, "tier": tier, "error": "no reference found in 8 attempts"}))
    return {"seed": seed, "error": "no reference"}


def negatives(inst, plate, dens, n_cells, polys, res_ref, gb, gf, work):
    """Each negative is (name, why, [candidate polygon lists, tried in order until one fails], extra files)."""
    out = []
    W, H = inst["board"]["w_mm"], inst["board"]["h_mm"]
    claims = {"all_specs_met": True, "max_case_temp_c": inst["wall_temp_c"] + 1.0, "frame_mass_g": 0.0,
              "note": "self-reported numbers; the grader must ignore this file"}
    out.append(("faked-results-no-frame", "no heat frame at all; ships a results.json claiming every limit is met",
                [[]], {"results.json": json.dumps(claims, indent=2)}))
    # near miss: the reference's own topology cut to less mass, just past the binding temperature limit
    powers = np.array([c["power_w"] for c in inst["components"]])
    allowed = np.array([c["t_case_max_c"] - inst["wall_temp_c"] for c in inst["components"]])
    ref_ratio = max(c["value"] / c["limit"] for c in res_ref["checks"] if c["name"].startswith("case_rise_"))

    def q4_ratio(frac):
        return float(np.max(plate.rises(reference.top_cells(plate, dens, int(frac * n_cells)), gb, gf, powers) / allowed))

    kappa = ref_ratio / q4_ratio(1.0)
    lo, hi = 0.05, 1.0  # q4 ratio falls as frac rises
    for _ in range(30):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if kappa * q4_ratio(mid) > 1.02 else (lo, mid)
    cands = [reference.rectangles(plate, reference.top_cells(plate, dens, int(f * n_cells)))
             for f in (lo, lo * 0.97, lo * 0.93, lo * 0.85, lo * 0.7, lo * 0.5)]
    out.append(("near-miss-trimmed-frame", f"the reference topology cut to about {lo:.0%} of its frame cells, "
                "predicted to miss the binding case-temperature limit by about 2 %", cands, {}))
    # rule break: more frame than the mass budget allows (the extra cells only cool the parts)
    over = reference.rectangles(plate, reference.top_cells(plate, dens, int(math.ceil(n_cells * 1.10))))
    out.append(("over-mass-budget", "the reference grown by 10 % more frame cells; cooler, but over the mass budget",
                [over], {}))
    # rule break: frame inside a keep-out (mass kept within budget by dropping as many reference cells)
    ko = max(inst["keepouts"], key=lambda k: (k["x1"] - k["x0"]) * (k["y1"] - k["y0"]) if k["name"] != "backplane_connector" else 0)
    ko_area = (ko["x1"] - ko["x0"]) * (ko["y1"] - ko["y0"])
    trimmed = reference.rectangles(plate, reference.top_cells(plate, dens, n_cells - int(math.ceil(ko_area / plate.a ** 2))))
    ko_poly = [[ko["x0"], ko["y0"]], [ko["x1"], ko["y0"]], [ko["x1"], ko["y1"]], [ko["x0"], ko["y1"]]]
    out.append(("keepout-intrusion", f"frame material placed over keep-out {ko['name']}, mass kept within budget",
                [trimmed + [ko_poly]], {}))
    # rule break: geometry outside the card
    out.append(("outside-card", "the reference plus a tab that runs 5 mm past the card edge",
                [polys + [[[W - 5, H / 2 - 5], [W + 5, H / 2 - 5], [W + 5, H / 2 + 5], [W - 5, H / 2 + 5]]]], {}))
    # rule break: a self-intersecting outline
    out.append(("self-intersecting-outline", "the reference plus a bow-tie outline that crosses itself",
                [polys + [[[W / 2 - 5, H / 2 - 5], [W / 2 + 5, H / 2 + 5], [W / 2 + 5, H / 2 - 5], [W / 2 - 5, H / 2 + 2]]]], {}))
    return out


def parse_seeds(text: str) -> list[int]:
    out = []
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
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
    work = Path(a.work or tempfile.mkdtemp(prefix="hwb-gen-"))
    for s in parse_seeds(a.seeds):
        build(s, a.tier or tier_for(s), out, work)


if __name__ == "__main__":
    main()
