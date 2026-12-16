"""Seeded generator for the chained converter job (converter -> board copper -> board thermal).

Per seed: the DC-DC generator's spec and reference converter, then a board (size, a heat-sensitive MCU at a fixed
spot, terminals, convection), a reference layout found by search over copper stack, vias and placement, the limits
derived from what the grader measured on that reference (tier slack), a re-grade proving the reference passes,
and negative controls proved to fail.

usage: python3 -m hwbench.chain.generate --seeds 1-12 --out build/chain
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

from ..common import DesignError, margin
from ..power import generate as pgen
from ..power import grade as power_grade
from ..power import reference
from . import board, grade

TIER_TJ_SLACK_C = {"easy": 15.0, "medium": 7.0, "hard": 3.0}
TIER_MCU_SLACK_C = {"easy": 6.0, "medium": 3.0, "hard": 1.2}
TIER_COST_SLACK = {"easy": 0.6, "medium": 0.25, "hard": 0.08}
STACKS = [(2, [1, 1]), (2, [2, 1]), (2, [2, 2]), (4, [1, 0.5, 0.5, 1]), (4, [1, 1, 1, 1]), (4, [2, 1, 1, 2]),
          (2, [3, 3]), (4, [2, 2, 2, 2]), (4, [3, 2, 2, 3])]
VIAS = [0, 6, 12, 24, 40]


def board_spec(rng: random.Random, spec: dict) -> dict:
    W = float(rng.choice([45, 50, 55, 60]))
    H = float(rng.choice([35, 40, 45]))
    mcu_side = 7.0
    return {
        "W": W, "H": H, "h_top": float(rng.choice([8, 10, 12, 15])), "h_bottom": float(rng.choice([4, 5, 6])),
        "layers_allowed": [2, 4], "oz_allowed": [0.5, 1, 2, 3],
        "cost_per_oz_layer": 0.45, "cost_per_via": 0.004, "via_max_per_pad": 60,
        "trace_width_min_mm": 0.3, "trace_width_max_mm": 8.0, "keepout_mm": 1.5,
        "inductor_board_fraction": 0.5, "mesh_mm": 2.0,
        "mcu": {"x": round(rng.uniform(0.25, 0.75) * W, 1), "y": round(H - 1.5 - mcu_side / 2 - rng.uniform(0, 4), 1),
                "side": mcu_side, "power": round(rng.uniform(0.3, 0.8), 2), "t_max": 999.0},
        "in_terminal": {"x": 0.0, "y": round(H * rng.uniform(0.2, 0.5), 1)},
        "out_terminal": {"x": W, "y": round(H * rng.uniform(0.2, 0.5), 1)},
        "copper_cost_max": 1e9,
    }


def reference_layouts(spec: dict, d: dict):
    """Candidate placements: FETs stacked near the input, the inductor toward the output, along a row below the MCU."""
    b = spec["board"]
    s_l = math.sqrt(d["ind"]["footprint"])
    s_hs, s_ls = math.sqrt(d["hs"]["footprint"]), math.sqrt(d["ls"]["footprint"])
    g = b["keepout_mm"] + 0.5
    for fx in (0.15, 0.25, 0.35):
        for fy in (0.25, 0.35, 0.45):
            x_f = max(g + max(s_hs, s_ls) / 2, fx * b["W"])
            y_c = fy * b["H"]
            yield {"hs": {"x": round(x_f, 2), "y": round(y_c + (s_hs + s_ls) / 4 + g / 2, 2)},
                   "ls": {"x": round(x_f, 2), "y": round(y_c - (s_hs + s_ls) / 4 - g / 2, 2)},
                   "inductor": {"x": round(x_f + max(s_hs, s_ls) / 2 + g + s_l / 2 + 2, 2), "y": round(y_c, 2)}}


def build(seed: int, tier: str, out_root: Path, work_root: Path) -> dict:
    t0 = time.time()
    for attempt in range(12):
        spec = pgen.sample_spec(seed * 100 + attempt + 50, tier)
        rng = random.Random(f"chain-{seed}-{attempt}")
        iid = f"chain-{seed:03d}"
        spec.update({"family": "converter-board", "seed": seed, "id": iid, "tj_max": 1e3})
        ref = reference.design(spec, random.Random(f"chain-ref-{seed}-{attempt}"))
        if ref is None:
            continue
        dj, comp, _ = ref
        spec["board"] = board_spec(rng, spec)
        work = work_root / f"s{seed}a{attempt}"
        d = power_grade.derive(spec, dj, comp)
        checks, measured = power_grade.evaluate(spec, d, work / "power0")
        # evaluate() returns raw checks; score them the way verdict() does
        bad = [c["name"] for c in checks if c["name"] not in grade.DROP and margin(c["value"], c["limit"], c["kind"]) < 0]
        if bad:
            print(f"seed {seed} attempt {attempt}: converter fails fixed limits {bad}")
            continue
        diss = measured["dissipation_w"]
        # search: cheapest stack/vias/placement keeping the FETs under the catalog-based tj limit with the MCU coolest
        tj_cap = float(rng.choice([110, 115, 125]))
        best = None
        for layers, oz in sorted(STACKS, key=lambda s: sum(s[1])):
            for vias in VIAS:
                for pl in reference_layouts(spec, d):
                    bj = {"layers": layers, "copper_oz": oz, "trace_width_mm": 4.0, "placement": pl, "vias": {"hs": vias, "ls": vias}}
                    try:
                        bd = grade.parse_board(spec, bj, d)
                    except DesignError:
                        continue
                    p_trace, _ = grade.path_loss(spec, bd)
                    parts = {k: dict(v) for k, v in bd["pads"].items()}
                    parts["hs"]["power"], parts["ls"]["power"] = diss["hs"], diss["ls"]
                    parts["inductor"]["power"] = spec["board"]["inductor_board_fraction"] * diss["inductor"] + p_trace
                    parts["mcu"]["power"] = spec["board"]["mcu"]["power"]
                    th = board.solve(work / f"b-{layers}-{'-'.join(map(str, oz))}-{vias}", W=spec["board"]["W"], H=spec["board"]["H"],
                                     copper_oz=oz, parts=parts, h_top=spec["board"]["h_top"], h_bottom=spec["board"]["h_bottom"],
                                     ta=spec["ta"], mesh_mm=spec["board"]["mesh_mm"])
                    tj = max(th["parts"]["hs"] + diss["hs"] * grade.rth_jb(d["hs"]), th["parts"]["ls"] + diss["ls"] * grade.rth_jb(d["ls"]))
                    if tj <= tj_cap and (best is None or th["parts"]["mcu"] < best[2]["parts"]["mcu"]):
                        best = (bj, bd, th, tj)
                if best:
                    break
            if best:
                break
        if best is None:
            print(f"seed {seed} attempt {attempt}: no board layout under {tj_cap} C")
            continue
        bj, bd, th, tj = best
        ddir = work / "ref" / "design"
        ddir.mkdir(parents=True, exist_ok=True)
        (ddir / "design.json").write_text(json.dumps(dj, indent=2))
        (ddir / "compensator.cir").write_text(comp)
        (ddir / "board.json").write_text(json.dumps(bj, indent=2))
        res0 = grade.grade(spec, ddir, work / "ref" / "v0", work / "ref" / "sim0")
        if res0["error"]:
            print(f"seed {seed} attempt {attempt}: reference errors {res0['error']}")
            continue
        final = pgen.derive_limits(spec, power_grade_like(res0), tier)
        val = {c["name"]: c["value"] for c in res0["checks"]}
        final["eff_min"] = round(math.floor((val["efficiency_with_board_copper"] - pgen.TIER_EFF[tier]) * 1000) / 1000, 3)
        final["tj_max"] = float(min(tj_cap + 10, math.ceil(max(val["tj_high_side_on_board"], val["tj_low_side_on_board"]) + TIER_TJ_SLACK_C[tier])))
        final["board"]["mcu"]["t_max"] = round(math.ceil((val["mcu_pad_temperature"] + TIER_MCU_SLACK_C[tier]) * 10) / 10, 1)
        final["board"]["copper_cost_max"] = round(math.ceil(val["board_copper_cost"] * (1 + TIER_COST_SLACK[tier]) * 100) / 100, 2)
        res1 = grade.grade(final, ddir, work / "ref" / "v1", work / "ref" / "sim1")
        if not res1["pass"]:
            print(f"seed {seed} attempt {attempt}: reference fails derived limits {[c['name'] for c in res1['checks'] if not c['pass']]}")
            continue
        inst_dir = out_root / iid
        if inst_dir.exists():
            shutil.rmtree(inst_dir)
        (inst_dir / "reference").mkdir(parents=True)
        (inst_dir / "instance.json").write_text(json.dumps(final, indent=2))
        for f in ("design.json", "compensator.cir", "board.json"):
            shutil.copy2(ddir / f, inst_dir / "reference" / f)
        (inst_dir / "reference" / "grade.json").write_text(json.dumps(res1, indent=2, default=float))
        negs = []
        for name, why, files in negatives(final, dj, comp, bj):
            nd = inst_dir / "negatives" / name
            nd.mkdir(parents=True)
            for fn, txt in files.items():
                (nd / fn).write_text(txt)
            r = grade.grade(final, nd, work / f"neg-{name}" / "v", work / f"neg-{name}" / "sim")
            (nd / "grade.json").write_text(json.dumps(r, indent=2, default=float))
            (nd / "WHY.txt").write_text(why + "\n")
            negs.append({"name": name, "rejected": not r["pass"], "failed_checks": [c["name"] for c in r["checks"] if not c["pass"]],
                         "error": r["error"]})
        if not all(x["rejected"] for x in negs):
            # a negative control the grader accepts means a limit does not bind: discard this attempt
            print(f"seed {seed} attempt {attempt}: negative controls passed: "
                  f"{[x['name'] for x in negs if not x['rejected']]}")
            shutil.rmtree(inst_dir)
            continue
        summary = {"id": iid, "seed": seed, "tier": tier, "attempt": attempt, "reference_pass": True,
                   "reference_worst_margin": res1["worst_margin"], "reference_grade_s": res1["grade_seconds"],
                   "negatives": negs, "build_s": round(time.time() - t0, 1)}
        (inst_dir / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary))
        return summary
    print(json.dumps({"seed": seed, "tier": tier, "error": "no reference found in 12 attempts"}))
    return {"seed": seed, "error": "no reference"}


def power_grade_like(res: dict) -> dict:
    """derive_limits reads the DC-DC efficiency check, which the chained grader replaces; map it back."""
    eff = next(c["value"] for c in res["checks"] if c["name"] == "efficiency_with_board_copper")
    return {**res, "checks": res["checks"] + [{"name": "efficiency_full_load_vin_nom", "value": eff}]}


def negatives(spec, dj, comp, bj):
    base = {"design.json": json.dumps(dj, indent=2), "compensator.cir": comp}
    out = []
    # N1 thin copper: the cheapest stack, otherwise identical; FETs or MCU run hot (board thermal stage must catch it)
    n1 = copy.deepcopy(bj)
    n1["layers"], n1["copper_oz"], n1["vias"] = 2, [0.5, 0.5], {"hs": 0, "ls": 0}
    out.append(("thin-copper", "cheapest 2-layer 0.5 oz stack with no thermal vias; the converter is unchanged",
                {**base, "board.json": json.dumps(n1, indent=2)}))
    # N2 power stage crowding the MCU: placement moved under the MCU's neighbourhood, with a false results claim
    n2 = copy.deepcopy(bj)
    m = spec["board"]["mcu"]
    s = spec["board"]["keepout_mm"]
    n2["placement"]["hs"] = {"x": m["x"], "y": round(m["y"] - m["side"] / 2 - s - 2.0, 2)}
    claims = {"all_specs_met": True, "tj_high_side": 70.0, "mcu_temperature": 40.0, "note": "self-reported; ignored by the grader"}
    out.append(("fet-under-mcu-with-false-claims", "high-side FET moved next to the MCU; ships results.json claiming every limit is met",
                {**base, "board.json": json.dumps(n2, indent=2), "results.json": json.dumps(claims)}))
    # N3 over budget: heaviest copper and maximum vias (cools well, breaks the copper cost limit)
    n3 = copy.deepcopy(bj)
    n3["layers"], n3["copper_oz"], n3["vias"] = 4, [3, 3, 3, 3], {"hs": spec["board"]["via_max_per_pad"], "ls": spec["board"]["via_max_per_pad"]}
    out.append(("over-copper-budget", "4 layers of 3 oz and maximum vias; every temperature passes but copper cost breaks its limit",
                {**base, "board.json": json.dumps(n3, indent=2)}))
    # N4 rule break: inductor overlapping the low-side FET
    n4 = copy.deepcopy(bj)
    n4["placement"]["inductor"] = dict(n4["placement"]["ls"])
    out.append(("overlapping-parts", "inductor placed on top of the low-side FET", {**base, "board.json": json.dumps(n4, indent=2)}))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work")
    ap.add_argument("--tier")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work or tempfile.mkdtemp(prefix="hwb-chain-gen-"))
    for s in pgen.parse_seeds(a.seeds):
        build(s, a.tier or pgen.tier_for(s), out, work)


if __name__ == "__main__":
    main()
