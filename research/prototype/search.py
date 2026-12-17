#!/usr/bin/env python3
"""Prototype search: NSGA-II over the wave-1 DC-DC design space on the existing grader, one instance per run.

The question it serves: how far are the wave-1 agent designs from a best-known design found by classical search?
Runs inside the pinned toolchain (tools/sandbox-run.sh), with the ngspice the board graded with.

usage: python3 research/prototype/search.py --instance <instance.json> --reference <reference design dir> --out <dir>
       [--pop 100] [--generations 200 | --evaluations 20000] [--workers 8] [--seed 1] [--max-hours H] [--omp N]

What is searched (the genome, coded for nsga2.py): switching frequency; inductor core (any in the catalog no taller
than the height limit), ripple ratio (sets L), extra turns above what saturation needs, wire, strands; both FETs (the
voltage-rated ones); the count of every voltage-rated capacitor in the output and the input bank; two compensator
targets (crossover as a fraction of fsw, phase margin to hold).
What is derived: the gap that gives L (wound as the generator's reference winds it), strands capped by the window fill,
and a Type-III compensator synthesised on the analytic averaged loop the reference designer uses (zeros at the LC corner,
poles at the ESR zero and half fsw), placed for the genome's crossover and margin targets and checked on the grader's
four loop points; when no placement meets the targets the best is kept and the grader decides.

How a design is evaluated (the existing grader, in stages, so a design that cannot pass costs little):
  0. the checks the grader computes without a simulation (fill, footprint, height, voltage ratings); a miss -> infeasible
  1. the grader's four loop-gain AC runs (sim.loop_gain); a loop limit missed -> infeasible
  2. the grader's own grade.evaluate with all seven simulations (the loop runs are reused): the verdict and the
     objectives, exactly as a full grade gives them
A design's constraint violation is the sum of the normalised margins it misses at the stage it reached.
Budget: every design that reached stage 1 or 2 is one evaluation; --evaluations sets how many (pop x generations).
The run ends by re-grading the found front from its files with grade.grade and requiring every value to match.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import math
import multiprocessing
import os
import pickle
import shutil
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "research" / "prototype"))

from hwbench.common import DesignError, SolverError, margin  # noqa: E402
from hwbench.power import catalog, grade, model, reference, sim  # noqa: E402
import nsga2  # noqa: E402
import quality  # noqa: E402
from regrade_wave1 import same  # noqa: E402

MU0 = model.MU0
RIPPLE = (0.05, 0.60)      # inductor ripple ratio, peak to peak over full load
TURNS_SPAN = 12            # extra turns above the saturation minimum
FC = (0.03, 0.20)          # target crossover / fsw
PM_SPAN = 25.0             # target phase margin above pm_min
COUNT_MAX = 40             # the grader's cap on any one part's count


def measured_sha(measured: dict) -> str:
    return hashlib.sha256(json.dumps(measured, sort_keys=True, default=float).encode()).hexdigest()


class Decoder:
    """The genome of one instance: bounds, admissible parts, and the step from genes to a design."""

    def __init__(self, spec: dict):
        self.spec = spec
        p = spec["parts"]
        self.cores = sorted(k for k, v in p["cores"].items() if v["height"] <= spec["height_max"])
        self.wires = sorted(p["wires"])
        self.fets = sorted(k for k, v in p["mosfets"].items() if v["vds"] >= spec["v_derate"] * spec["vin_max"])
        self.cout = sorted(k for k, v in p["caps"].items() if v["v"] >= spec["v_derate"] * spec["vout"])
        self.cin = sorted(k for k, v in p["caps"].items() if v["v"] >= spec["v_derate"] * spec["vin_max"])
        self.space = nsga2.Space([
            (math.log(spec["fsw_min"]), math.log(spec["fsw_max"]), "f"), (0, len(self.cores) - 1, "c"),
            (math.log(RIPPLE[0]), math.log(RIPPLE[1]), "f"), (0, TURNS_SPAN, "i"), (0, len(self.wires) - 1, "c"),
            (1, COUNT_MAX, "i"), (0, len(self.fets) - 1, "c"), (0, len(self.fets) - 1, "c"),
        ] + [(0, COUNT_MAX, "i")] * (len(self.cout) + len(self.cin)) + [(FC[0], FC[1], "f"), (0.0, PM_SPAN, "f")])

    def _l_for(self, n: int, core: dict, gap_mm: float) -> float:
        parts = {"cores": {"x": dict(core)}, "wires": {"AWG40": catalog.WIRES["AWG40"]}}
        return model.inductor({"inductor": {"core": "x", "turns": n, "gap_mm": gap_mm, "wire": "AWG40", "strands": 1}}, parts)["L"]

    def _n_min(self, core: dict, l_t: float, fsw: float) -> int:
        s = self.spec
        d_i = s["vout"] * (1 - s["vout"] / s["vin_max"]) / (l_t * fsw)
        mat = catalog.MATERIALS[core["material"]]
        return max(1, math.ceil(l_t * (s["iout"] + d_i / 2) / (s["bsat_derate"] * mat["bsat_100c_t"] * core["ae"] * 1e-6)))

    @staticmethod
    def _gap(core: dict, n: int, l_t: float) -> tuple[float | None, str | None]:
        """The gap that gives L on n turns (the reference designer's fixed point on the fringing factor)."""
        ae = core["ae"] * 1e-6
        mu = catalog.MATERIALS[core["material"]]["mu_r"]
        lg, lg_new = 1e-4, 0.0
        for _ in range(30):
            f = 1 + (lg / math.sqrt(ae)) * math.log(2 * core["hw"] * 1e-3 / lg)
            lg_new = MU0 * n * n * ae * f / l_t - core["le"] * 1e-3 / mu
            if lg_new <= 2e-5:
                break
            lg = 0.5 * lg + 0.5 * lg_new
        if lg_new <= 2e-5:
            return None, "turns-too-few"      # even ungapped, so few turns give less inductance than asked
        if lg * 1e3 > model.GAP_MAX_MM:
            return None, "turns-too-many"     # L on so many turns would need a gap beyond the limit
        return round(lg * 1e3, 4), None

    def design(self, x) -> tuple[dict | None, str | None]:
        s = self.spec
        fsw = float(max(s["fsw_min"], min(s["fsw_max"], round(math.exp(x[0])))))   # whole hertz
        core = s["parts"]["cores"][self.cores[int(x[1])]]
        wire = s["parts"]["wires"][self.wires[int(x[4])]]
        l_t = s["vout"] * (1 - s["vout"] / s["vin_max"]) / (math.exp(x[2]) * s["iout"] * fsw)
        n = self._n_min(core, l_t, fsw) + int(x[3])
        gap, why = self._gap(core, n, l_t)
        area_ins = math.pi * (wire["d_ins"] / 2) ** 2
        while why == "turns-too-few" and n < 200 and n * area_ins <= model.WINDOW_FILL_MAX * core["aw"]:
            n += 1
            gap, why = self._gap(core, n, l_t)
        if why:
            return None, why
        strands = min(int(x[5]), int(model.WINDOW_FILL_MAX * core["aw"] / (n * area_ins)))
        if strands < 1:
            return None, "fill"
        counts = [int(c) for c in x[8:8 + len(self.cout) + len(self.cin)]]
        cout = [{"part": k, "count": c} for k, c in zip(self.cout, counts[:len(self.cout)]) if c > 0]
        cin = [{"part": k, "count": c} for k, c in zip(self.cin, counts[len(self.cout):]) if c > 0]
        if not cout or not cin:
            return None, "empty-bank"
        return {"fsw_hz": fsw, "inductor": {"core": self.cores[int(x[1])], "turns": n, "gap_mm": gap,
                                            "wire": self.wires[int(x[4])], "strands": strands},
                "high_side": self.fets[int(x[6])], "low_side": self.fets[int(x[7])],
                "output_caps": cout, "input_caps": cin}, None

    def encode(self, design: dict) -> list[float]:
        """Genes for an existing design (a seed for the search), as close as the genome allows."""
        s = self.spec
        ind = design["inductor"]
        core = s["parts"]["cores"][ind["core"]]
        fsw = design["fsw_hz"]
        l = self._l_for(ind["turns"], core, ind["gap_mm"])
        r = s["vout"] * (1 - s["vout"] / s["vin_max"]) / (l * s["iout"] * fsw)
        counts = lambda keys, bank: [float(next((e["count"] for e in bank if e["part"] == k), 0)) for k in keys]
        x = [math.log(fsw), float(self.cores.index(ind["core"])), math.log(min(max(r, RIPPLE[0]), RIPPLE[1] * 0.999)),
             float(max(0, ind["turns"] - self._n_min(core, l, fsw))), float(self.wires.index(ind["wire"])),
             float(ind["strands"]), float(self.fets.index(design["high_side"])), float(self.fets.index(design["low_side"]))]
        x += counts(self.cout, design["output_caps"]) + counts(self.cin, design["input_caps"])
        x += [0.5 * (FC[0] + FC[1]), PM_SPAN / 2]
        return self.space.encode(np.array(x, float)).tolist()


def synthesize(spec: dict, d: dict, fc_t: float, pm_t: float, gm_t: float, fc_lim: float):
    """Type-III compensator for power stage d with crossover fc_t at nominal line and full load: of the zero and pole
    placements, the one with the best worst-case analytic phase margin over the grader's four loop points among those
    meeting pm_t, gm_t and fc_lim everywhere; when none does, the best placement anyway.
    (comp dict, worst-case analytic metrics, placement) or None."""
    ctl = spec["controller"]
    fsw = d["fsw"]
    f_lc = 1 / (2 * math.pi * math.sqrt(d["ind"]["L"] * d["cout"]["C"]))
    f_esr = 1 / (2 * math.pi * d["cout"]["ESR"] * d["cout"]["C"])
    f = np.logspace(1, math.log10(fsw), 400)
    R1 = 10e3
    Rb = R1 * ctl["vref"] / (spec["vout"] - ctl["vref"])
    best = ok = None
    for kz1 in (0.5, 0.7, 1.0):
        for kz2 in (0.5, 0.7, 1.0):
            for kp in (0.5, 1.0):
                C3 = 1 / (2 * math.pi * R1 * kz2 * f_lc)
                R3 = 1 / (2 * math.pi * min(f_esr, kp * fsw / 2) * C3)
                if R3 >= R1:
                    continue
                fz1, fp3 = kz1 * f_lc, kp * fsw / 2

                def comp_for(R2):
                    return {"R1": R1, "R2": R2, "R3": R3, "C3": C3, "C1": 1 / (2 * math.pi * R2 * fz1),
                            "C2": 1 / (2 * math.pi * R2 * fp3), "Rb": Rb}

                lo, hi = 10.0, 5e6
                for _ in range(50):
                    mid = math.sqrt(lo * hi)
                    t = abs(reference.analytic_loop(spec, d, comp_for(mid), spec["vin_nom"], spec["iout"], np.array([fc_t]))[0])
                    lo, hi = (mid, hi) if t < 1 else (lo, mid)
                c = comp_for(math.sqrt(lo * hi))
                if not (1.0 <= c["R2"] <= 100e6 and 1e-12 <= min(c["C1"], c["C2"], c["C3"]) and max(c["C1"], c["C2"], c["C3"]) <= 10e-6):
                    continue
                worst = {"pm": 999.0, "gm": 999.0, "fc": 0.0}
                good = True
                for vin in (spec["vin_min"], spec["vin_max"]):
                    for il in (spec["iout"], 0.1 * spec["iout"]):
                        m = reference.loop_metrics(reference.analytic_loop(spec, d, c, vin, il, f), f)
                        if m is None:
                            good = False
                            break
                        worst["fc"], worst["pm"], worst["gm"] = max(worst["fc"], m[0]), min(worst["pm"], m[1]), min(worst["gm"], m[2])
                    if not good:
                        break
                if not good:
                    continue
                m = (c, worst, {"kz1": kz1, "kz2": kz2, "kp": kp})
                if best is None or worst["pm"] > best[1]["pm"]:
                    best = m
                if worst["pm"] >= pm_t and worst["gm"] >= gm_t and worst["fc"] <= fc_lim and (ok is None or worst["pm"] > ok[1]["pm"]):
                    ok = m
    return ok or best


class Blocked(Exception):
    pass


def staged_evaluate(spec: dict, d: dict, work: Path, allow: set, cache: dict):
    """grade.evaluate with only the allowed simulations ('l' loop gain, 't' transient); the others raise at once, and
    every simulation that ran is kept in cache for the next call, so the full call sees exactly its own seven results."""
    o_tran, o_loop = sim.transient, sim.loop_gain

    def tran(sp, dd, vin, wk, tag):
        k = ("t", vin)
        if k in cache:
            return cache[k]
        if "t" not in allow:
            raise Blocked()
        cache[k] = o_tran(sp, dd, vin, wk, tag)
        return cache[k]

    def loop(sp, dd, vin, il, wk, tag):
        k = ("l", vin, il)
        if k in cache:
            return cache[k]
        if "l" not in allow:
            raise Blocked()
        cache[k] = o_loop(sp, dd, vin, il, wk, tag)
        return cache[k]

    sim.transient, sim.loop_gain = tran, loop
    try:
        return grade.evaluate(spec, d, work)
    finally:
        sim.transient, sim.loop_gain = o_tran, o_loop


def settled(checks: list[dict]) -> tuple[list[dict], float]:
    """The grader's margin rule on checks {name, value, limit, kind}; returns them with margin and pass, and the total
    normalised violation."""
    cv = 0.0
    for c in checks:
        v = c.get("value")
        if v is None or not math.isfinite(float(v)):
            c["margin"], c["pass"] = -1.0, False
        else:
            c["margin"] = round(margin(float(v), float(c["limit"]), c["kind"]), 6)
            c["pass"] = c["margin"] >= 0
        if not c["pass"]:
            cv += -c["margin"]
    return checks, cv


CTX = {}


def _init(spec, dec, ref_point, omp):
    CTX.update(spec=spec, dec=dec, ref_point=ref_point)
    if omp:
        os.environ["OMP_NUM_THREADS"] = str(omp)


def evaluate_one(code) -> dict:
    """One design (a code on the unit hypercube) through the stages: a record for the search."""
    spec, dec, ref_point = CTX["spec"], CTX["dec"], CTX["ref_point"]
    code = np.asarray(code, float)
    x = dec.space.decode(code)
    t0, c0 = time.time(), os.times()
    rec = {"x": code.tolist(), "v": x.tolist(), "stage": 0, "cv": 0.0, "fail": [], "obj": None, "static_obj": None,
           "n_tran": 0, "n_loop": 0}
    work = Path(tempfile.mkdtemp(prefix="hwb-search-"))
    cache: dict = {}
    try:
        try:
            design, why = dec.design(x)
            if why:
                rec.update(fail=[why], cv=1.0)
                return rec
            design = json.loads(json.dumps(design))
            p = spec["parts"]
            d0 = {"fsw": design["fsw_hz"], "ind": model.inductor(design, p),
                  "hs": p["mosfets"][design["high_side"]], "ls": p["mosfets"][design["low_side"]],
                  "cout": model.cap_bank(design["output_caps"], p, spec["vout"], "output_caps"),
                  "cin": model.cap_bank(design["input_caps"], p, spec["vin_max"], "input_caps")}
            fp = d0["ind"]["footprint"] + d0["hs"]["footprint"] + d0["ls"]["footprint"] + d0["cout"]["footprint"] + d0["cin"]["footprint"]
            cost = quality.bom_cost(design, spec)
            rec["static_obj"] = [fp, cost, 1.0 / design["fsw_hz"]]
            checks, cv = settled([
                {"name": "winding_fill", "value": d0["ind"]["fill"], "limit": model.WINDOW_FILL_MAX, "kind": "max"},
                {"name": "board_footprint", "value": fp, "limit": spec["footprint_max"], "kind": "max"},
                {"name": "inductor_height", "value": p["cores"][d0["ind"]["core"]]["height"], "limit": spec["height_max"], "kind": "max"},
                {"name": "output_cap_voltage_rating_ratio", "value": min(it["v"] for it in d0["cout"]["items"]) / spec["vout"], "limit": spec["v_derate"], "kind": "min"},
                {"name": "input_cap_voltage_rating_ratio", "value": min(it["v"] for it in d0["cin"]["items"]) / spec["vin_max"], "limit": spec["v_derate"], "kind": "min"},
                {"name": "fet_vds_rating_ratio", "value": min(d0["hs"]["vds"], d0["ls"]["vds"]) / spec["vin_max"], "limit": spec["v_derate"], "kind": "min"},
            ])
            if cv > 0:
                rec.update(fail=[c["name"] for c in checks if not c["pass"]], cv=cv,
                           margins={c["name"]: c["margin"] for c in checks if not c["pass"]})
                return rec
            syn = synthesize(spec, d0, x[-2] * design["fsw_hz"], spec["pm_min"] + x[-1], spec["gm_min"] + 2.0,
                             0.95 * spec["fc_max_ratio"] * design["fsw_hz"])
            if syn is None:
                rec.update(fail=["no-compensator"], cv=1.0)
                return rec
            comp, loop, place = syn
            comp_text = reference.comp_netlist(comp)
            d = grade.derive(spec, design, comp_text)
            rec["design"], rec["comp"], rec["place"] = design, comp_text, place
            rec["loop_analytic"] = {k: round(v, 4) for k, v in loop.items()}
            try:
                staged_evaluate(spec, d, work, {"l"}, cache)
            except Blocked:
                pass
            lp = [v for k, v in cache.items() if k[0] == "l"]
            rec["n_loop"] = len(lp)
            if len(lp) != 4:
                raise SolverError(f"loop gain ran at {len(lp)} of 4 points")
            rec["stage"] = 1
            pms = [q["pm"] if q["pm"] is not None else -999.0 for q in lp]
            gms = [q["gm"] if q["gm"] is not None else -999.0 for q in lp]
            fcs = [q["fc"] if q["fc"] is not None else 1e12 for q in lp]
            checks, cv = settled([
                {"name": "phase_margin_worst", "value": min(pms), "limit": spec["pm_min"], "kind": "min"},
                {"name": "gain_margin_worst", "value": min(gms), "limit": spec["gm_min"], "kind": "min"},
                {"name": "crossover_below_fsw_fraction", "value": max(fcs) / d["fsw"], "limit": spec["fc_max_ratio"], "kind": "max"},
            ])
            if cv > 0:
                rec.update(fail=[c["name"] for c in checks if not c["pass"]], cv=cv,
                           margins={c["name"]: c["margin"] for c in checks if not c["pass"]})
                return rec
            checks, measured = staged_evaluate(spec, d, work, {"l", "t"}, cache)
            rec["n_tran"] = sum(1 for k in cache if k[0] == "t")
            rec["stage"] = 2
            checks, cv = settled(checks)
            rec["cv"] = cv
            rec["fail"] = [c["name"] for c in checks if not c["pass"]]
            rec["margins"] = {c["name"]: c["margin"] for c in checks if not c["pass"]}
            rec["check_values"] = {c["name"]: c["value"] for c in checks}
            rec["measured_sha256"] = measured_sha(measured)
            if cv <= 0:
                rec["obj"] = [-checks[[c["name"] for c in checks].index("efficiency_full_load_vin_nom")]["value"],
                              checks[[c["name"] for c in checks].index("board_footprint")]["value"], cost]
                rec["q"] = quality.quality((-rec["obj"][0], rec["obj"][1], rec["obj"][2]), ref_point)
        except (DesignError, SolverError) as exc:
            rec.update(cv=rec["cv"] + 10.0, fail=rec["fail"] + [f"{type(exc).__name__}: {exc}"[:200]])
    finally:
        shutil.rmtree(work, ignore_errors=True)
        c1 = os.times()
        rec["wall"] = round(time.time() - t0, 3)
        rec["cpu"] = round((c1.children_user - c0.children_user) + (c1.children_system - c0.children_system), 3)
    return rec


def plain(rec: dict) -> dict:
    """A record as the search sees it."""
    return {"cv": rec["cv"], "obj": tuple(rec["obj"]) if rec["obj"] else None, "stage": rec["stage"],
            "static_obj": tuple(rec["static_obj"]) if rec["static_obj"] else (1e9, 1e9, 0.0)}


def final_grade(job):
    """grade.grade on a design's files, the way a submission is graded; compared with the staged evaluation's values."""
    key, ddir, inst_path, staged_values, staged_sha = job
    inst = json.loads(Path(inst_path).read_text())
    tmp = Path(tempfile.mkdtemp(prefix="hwb-final-"))
    try:
        t0 = time.time()
        res = grade.grade(inst, Path(ddir), tmp / "verifier", tmp / "sim")
        wall = time.time() - t0
        values = {c["name"]: c["value"] for c in res["checks"]}
        diffs = []
        if staged_values is not None and (res["error"] is not None or values != staged_values):
            diffs.append("check values differ from the staged evaluation")
        if staged_sha and staged_sha != measured_sha(res["measured"]):
            diffs.append("measured differ")
        return key, {"pass": res["pass"], "reward": res["reward"], "error": res["error"], "identical": not diffs,
                     "diffs": diffs, "grade_seconds": round(wall, 2), "worst_margin": res["worst_margin"], "result": res}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance", required=True)
    ap.add_argument("--reference", required=True, help="the generator's reference design dir (design.json, compensator.cir[, grade.json])")
    ap.add_argument("--out", required=True)
    ap.add_argument("--pop", type=int, default=100)
    ap.add_argument("--generations", type=int, default=200)
    ap.add_argument("--evaluations", type=int, default=0, help="derive the generations from this budget (pop x generations)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--max-hours", type=float, default=0.0, help="stop after this wall time, at a generation boundary")
    ap.add_argument("--omp", type=int, default=0, help="OMP_NUM_THREADS for ngspice (0: the image's)")
    ap.add_argument("--resume", default="", help="an earlier run's log (stdout): continue from its last HWB-CKPT generation")
    a = ap.parse_args()
    spec = json.loads(Path(a.instance).read_text())
    out = Path(a.out)
    if (out / "final.json").exists():
        sys.exit(f"{out} already holds a finished search")
    out.mkdir(parents=True, exist_ok=True)
    gens = a.generations if not a.evaluations else max(1, round(a.evaluations / a.pop) - 1)
    dec = Decoder(spec)
    ref_design = json.loads((Path(a.reference) / "design.json").read_text())
    ref_point = quality.reference_point(spec, ref_design)
    t_start = time.time()
    log = open(out / "progress.log", "a")

    def say(msg):
        line = f"[search {time.strftime('%H:%M:%S', time.gmtime())}] {msg}"
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    ctx = multiprocessing.get_context("fork")
    ng = os.popen('ngspice -v 2>&1 | grep -m1 -o "ngspice-[0-9]*"').read().strip()
    say(f"instance {spec['id']} tier {spec['tier']} seed {a.seed} pop {a.pop} generations {gens} workers {a.workers} "
        f"genome {dec.space.n} ngspice {ng} OMP_NUM_THREADS={os.environ.get('OMP_NUM_THREADS')} HOME={os.environ.get('HOME')} "
        f"ref_point {ref_point}")
    archive = {"n": 0, "core_s": 0.0, "recs": []}
    results = open(out / "results.jsonl", "a")

    def take(recs):
        for r in recs:
            archive["n"] += 1
            archive["core_s"] += r["cpu"]
            r["n"] = archive["n"]
            archive["recs"].append(r)
            results.write(json.dumps(r, default=float) + "\n")
        results.flush()

    def run_batch(codes):
        with ProcessPoolExecutor(max_workers=a.workers, mp_context=ctx, initializer=_init,
                                 initargs=(spec, dec, ref_point, a.omp)) as ex:
            recs = list(ex.map(evaluate_one, [c for c in codes], chunksize=1))
        take(recs)
        return [plain(r) for r in recs]

    # the generator's reference, graded from its files: the baseline Q_ref on this toolchain
    gen_ref = json.loads((Path(a.reference) / "grade.json").read_text()) if (Path(a.reference) / "grade.json").is_file() else None
    with ProcessPoolExecutor(max_workers=1, mp_context=ctx) as ex:
        ref_full = ex.submit(final_grade, ("reference", a.reference, a.instance, {}, None)).result()[1]
    ref_obj = quality.objectives(ref_full["result"], ref_design, spec) if not ref_full["error"] else None
    q_ref = quality.quality(ref_obj, ref_point) if ref_obj else 0.0
    say(f"reference: pass={ref_full['pass']} obj={ref_obj} Q_ref={q_ref:.6g} grade_s={ref_full['grade_seconds']} "
        + (f"generator_grade_identical={not same(gen_ref, ref_full['result'])}" if gen_ref else "no generator grade to compare")
        + f" error={ref_full['error']}")
    # the initial population: the reference as the genome codes it, then random genes with the capacitor counts
    # skewed small (a uniform count of every part makes banks of thousands of microfarads, which fail on footprint)
    rng = np.random.default_rng(a.seed + 1)
    init = rng.random((a.pop, dec.space.n))
    nc = len(dec.cout) + len(dec.cin)
    used = rng.random((a.pop, nc)) >= 0.55                      # most parts absent from a bank
    count = 1 + np.floor(9 * rng.random((a.pop, nc)) ** 2)      # 1 to 10 when present
    init[:, 8:8 + nc] = np.where(used, (count + 0.5) / (COUNT_MAX + 1), 0.0)
    init[0] = dec.encode(ref_design)
    search = nsga2.NSGA2(dec.space, run_batch, seed=a.seed)
    marked = [0]
    budget = a.pop * (gens + 1)

    # Resume. The box's own files die with the box, so a run's durable record is its stdout: one HWB-CHUNK line of
    # new records and one HWB-CKPT line of search state per generation. A resumed run rebuilds the archive from the
    # earlier log's chunks up to its last checkpoint, re-emits them (each log stands alone), and continues the search
    # from that generation, so a stop loses at most the generation in flight.
    resume_state = None
    if a.resume:
        ckpt, chunks = None, []
        for line in open(a.resume, errors="replace"):
            if line.startswith("HWB-CKPT "):
                _, g, blob = line.split(" ", 2)
                ckpt = (int(g), blob.strip())
            elif line.startswith("HWB-CHUNK "):
                _, g, n_after, blob = line.split(" ", 3)
                chunks.append((int(g), line.rstrip("\n"), blob.strip()))
        if ckpt is None:
            sys.exit(f"--resume {a.resume}: no HWB-CKPT line")
        resume_state = pickle.loads(gzip.decompress(base64.b64decode(ckpt[1])))
        for g, raw, blob in chunks:
            if g > ckpt[0]:
                continue
            text = gzip.decompress(base64.b64decode(blob)).decode()
            take([json.loads(t) for t in text.splitlines() if t.strip()])
            print(raw, flush=True)
        marked[0] = len(archive["recs"])
        say(f"resumed from {a.resume}: generation {ckpt[0]}, {archive['n']} records, {resume_state['n_eval']} evaluated")

    def on_generation(g, s):
        new = archive["recs"][marked[0]:]
        marked[0] = len(archive["recs"])
        feas = [r for r in archive["recs"] if r["obj"]]
        pts = [(-r["obj"][0], r["obj"][1], r["obj"][2]) for r in feas]
        summ = {"g": g, "n_records": archive["n"], "n_feasible": len(feas), "pop_feasible": sum(1 for r in s.recs if r["cv"] <= 0),
                "pop_stage": [sum(1 for r in s.recs if r["stage"] == k) for k in range(3)],
                "hv_front": round(quality.hypervolume_3d(pts, ref_point), 6) if pts else 0.0,
                "best_q": round(max((r["q"] for r in feas), default=0.0), 6), "q_ref": round(q_ref, 6),
                "core_s": round(archive["core_s"], 1), "wall_s": round(time.time() - t_start, 1)}
        fails = {}
        for r in new:
            for f in r["fail"][:1]:
                fails[f.split(":")[0]] = fails.get(f.split(":")[0], 0) + 1
        summ["first_fail"] = dict(sorted(fails.items(), key=lambda kv: -kv[1])[:6])
        say("GEN " + json.dumps(summ))
        if g < 2 or a.pop <= 60:
            for r in new[:3]:
                say("  sample " + json.dumps({k: r.get(k) for k in ("stage", "fail", "margins", "obj", "q", "place", "loop_analytic", "n_tran", "n_loop", "wall", "cpu")}, default=float)[:600])
        chunk = base64.b64encode(gzip.compress("\n".join(json.dumps(r, default=float) for r in new).encode(), 6)).decode()
        print(f"HWB-GEN {json.dumps(summ)}", flush=True)
        print(f"HWB-CHUNK {g} {marked[0]} {chunk}", flush=True)
        ckpt = base64.b64encode(gzip.compress(pickle.dumps(s.state(), protocol=4), 6)).decode()
        print(f"HWB-CKPT {g} {ckpt}", flush=True)
        if a.max_hours and time.time() - t_start > a.max_hours * 3600:
            raise TimeoutError(f"--max-hours {a.max_hours} reached after generation {g}")

    stopped = None
    try:
        search.run(a.pop, gens, initial=init, on_generation=on_generation, resume=resume_state)
    except TimeoutError as exc:
        stopped = str(exc)
        say(stopped)
    recs = archive["recs"]
    feas = [i for i, r in enumerate(recs) if r["obj"]]
    front = [i for i in feas if not any(nsga2._dominates({"cv": 0.0, "obj": tuple(recs[j]["obj"])}, {"cv": 0.0, "obj": tuple(recs[i]["obj"])})
                                                for j in feas if j != i)]
    # the found front, each re-graded from its files with grade.grade and compared with the staged evaluation
    jobs = []
    for j, i in enumerate(front):
        dd = out / "designs" / f"{j:03d}"
        dd.mkdir(parents=True, exist_ok=True)
        (dd / "design.json").write_text(json.dumps(recs[i]["design"], indent=2) + "\n")
        (dd / "compensator.cir").write_text(recs[i]["comp"])
        jobs.append((f"{j:03d}", str(dd), a.instance, recs[i]["check_values"], recs[i]["measured_sha256"]))
    with ProcessPoolExecutor(max_workers=a.workers, mp_context=ctx) as ex:
        final = dict(ex.map(final_grade, jobs)) if jobs else {}
    for j, (k, f) in enumerate(final.items()):
        rec = recs[front[j]]
        f["q"] = rec["q"] if f["pass"] and f["identical"] else None
        f["obj"] = [-rec["obj"][0], rec["obj"][1], rec["obj"][2]] if f["identical"] else None   # (efficiency, footprint, cost)
    passing = [f for f in final.values() if f["pass"] and f["q"] is not None]
    q_best = max((f["q"] for f in passing), default=q_ref)
    best = max(passing, key=lambda f: f["q"])["obj"] if passing else list(ref_obj or (0, 0, 0))
    summary = {
        "instance": spec["id"], "tier": spec["tier"], "seed": a.seed, "pop": a.pop, "generations": search.generation,
        "budget": budget, "evaluations": sum(1 for r in recs if r["stage"] >= 1), "records": len(recs),
        "stage_reached": {str(k): sum(1 for r in recs if r["stage"] == k) for k in range(3)},
        "feasible": len(feas), "front": len(front), "stopped": stopped,
        "ngspice_runs": {"transient": sum(r["n_tran"] for r in recs), "loop": sum(r["n_loop"] for r in recs)},
        "core_seconds": round(archive["core_s"], 1), "wall_seconds": round(time.time() - t_start, 1), "workers": a.workers,
        "omp_num_threads": os.environ.get("OMP_NUM_THREADS"), "home": os.environ.get("HOME"), "ngspice": ng,
        "reference": {"pass": ref_full["pass"], "objectives": ref_obj, "q": q_ref, "grade_seconds": ref_full["grade_seconds"],
                      "generator_grade_identical": (not same(gen_ref, ref_full["result"])) if gen_ref else None},
        "reference_point": ref_point,
        "best": {"q": q_best, "objectives": best,
                 "front_hypervolume": quality.hypervolume_3d([tuple(f["obj"]) for f in passing], ref_point)},
        "final_regrade": {"pass": sum(1 for f in final.values() if f["pass"]), "identical": sum(1 for f in final.values() if f["identical"]),
                          "total": len(final), "grade_seconds_max": round(max((f["grade_seconds"] for f in final.values()), default=0), 2)},
    }
    (out / "final.json").write_text(json.dumps({"summary": summary, "reference": ref_full, "front": final}, indent=1, default=float) + "\n")
    say("DONE " + json.dumps(summary))
    print("HWB-DONE " + json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
