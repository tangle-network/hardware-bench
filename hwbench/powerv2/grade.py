"""v2 power family grader. Reads only design/design.json and design/compensator.cir, rebuilds the wave-1 models,
adds the electro-thermal fixed point, checks every wave-1 limit at nominal, four PVT corners and a seeded Monte Carlo
yield sample, and scores feasible designs by clipped gap closed over (Q - Q_ref) / (Q_best - Q_ref).

usage: python3 -m hwbench.powerv2.grade --instance instance.json --design /app/design --out /logs/verifier
"""
from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..common import DesignError, SolverError, env_threads, margin
from ..power import catalog, grade as w1grade, model, sim
from . import pvt, quality

FAMILY = "powerv2"
MC_CHUNK = 50


def _round9(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    if isinstance(v, int):
        return v
    if not math.isfinite(v) or v == 0.0:
        return 0.0 if v == 0.0 else v
    return float(f"{v:.9g}")


def _round_tree(obj):
    if isinstance(obj, dict):
        return {k: _round_tree(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round_tree(v) for v in obj]
    return _round9(obj)


def derive(spec: dict, design: dict, comp_text: str) -> dict:
    return w1grade.derive(spec, design, comp_text)


def _check_point(spec: dict, d0: dict, theta: dict, work: Path, n_iter: int) -> tuple[list[dict], dict]:
    """Simulate one operating/tolerance point and return its wave-1 checks plus measured quantities."""
    tag = theta["name"]
    vin, ta = theta["vin"], theta["ta"]
    d = pvt.perturb(d0, theta)
    spec_run = {**spec, "rds_hot_factor": 1.0}
    alpha = (spec["rds_hot_factor"] - 1.0) / 75.0
    fsw, ind0 = d0["fsw"], d0["ind"]
    drv = spec["driver"]

    hs_r25 = d["hs"]["rds_on"]
    ls_r25 = d["ls"]["rds_on"]
    hs_rt = hs_r25 * (1.0 + alpha * (ta + pvt.TRIAL_DT - 25.0))
    ls_rt = ls_r25 * (1.0 + alpha * (ta + pvt.TRIAL_DT - 25.0))
    tr = None
    et = {}
    for it in range(n_iter):
        d["hs"]["rds_on"], d["ls"]["rds_on"] = hs_rt, ls_rt
        d["ind"]["Rdc"] = ind0["Rdc"] * (1.0 + pvt.ALPHA_CU * (ta - 100.0))
        tr = sim.transient(spec_run, d, vin, work, f"{tag}_it{it}")
        p_core = model.core_loss(d["ind"], fsw, tr["il_max_full"] - tr["il_min_full"])
        p_sw = model.mosfet_switching_loss(d0["hs"], vin, tr["il_min_full"], tr["il_max_full"], fsw,
                                           drv["vdrv"], drv["rdrv"])
        p_coss = 0.5 * (d0["hs"]["coss"] + d0["ls"]["coss"]) * vin ** 2 * fsw
        p_qrr = d0["ls"]["qrr"] * vin * fsw
        et = {
            "hs": pvt.solve_tj(ta, tr["p_hs_sim"], p_sw + p_coss + p_qrr, hs_r25, hs_rt, alpha, d0["hs"]["rth_ja"]),
            "ls": pvt.solve_tj(ta, tr["p_ls_sim"], 0.0, ls_r25, ls_rt, alpha, d0["ls"]["rth_ja"]),
        }
        hs_rt, ls_rt = et["hs"]["rds"], et["ls"]["rds"]

    # Winding copper resistance and core temperature with self-heating feedback (4 analytic steps).
    rdc_t = d["ind"]["Rdc"]
    for _ in range(4):
        d["ind"]["Rdc"] = rdc_t
        p_cu = model.copper_loss(d["ind"], tr["il_dc"], tr["il_ripple_rms"], fsw)
        dt_ind = (p_cu + p_core) * model.inductor_rth(d0["ind"])
        rdc_t = ind0["Rdc"] * (1.0 + pvt.ALPHA_CU * (ta + dt_ind - 100.0))
    d["ind"]["Rdc"] = rdc_t
    p_cu = model.copper_loss(d["ind"], tr["il_dc"], tr["il_ripple_rms"], fsw)
    dt_ind = (p_cu + p_core) * model.inductor_rth(d0["ind"])
    t_core = ta + dt_ind
    bsat_t = catalog.MATERIALS[d0["ind"]["material"]]["bsat_100c_t"] * max(0.1, 1.0 - pvt.ALPHA_BS * max(0.0, t_core - 100.0))
    b_pk = model.b_peak(d0["ind"], tr["il_peak"])

    p_ac = rdc_t * (model.skin_factor(d0["ind"]["wire_d"], fsw) - 1.0) * tr["il_ripple_rms"] ** 2
    p_gate = (d0["hs"]["qg"] + d0["ls"]["qg"]) * vin * fsw
    p_in = tr["p_in_sim"] + p_core + p_ac + p_sw + p_coss + p_qrr + p_gate
    eff = tr["p_out"] / p_in if p_in > 0 else 0.0

    loop_pts = [(vin, spec["iout"]), (vin, spec["iout"] * 0.1)]
    with ThreadPoolExecutor(max_workers=2) as ex:
        lp = list(ex.map(lambda pt: sim.loop_gain(spec_run, d, pt[0], pt[1], work, f"{tag}_lp_{pt[1]:.3g}"), loop_pts))

    def cap_util(bank, i_rms):
        g = sum(it["count"] / it["esr"] for it in bank["items"])
        return max((i_rms * (1 / it["esr"]) / g) / it["irms_each"] for it in bank["items"])

    pms = [p["pm"] if p["pm"] is not None else -999.0 for p in lp]
    gms = [p["gm"] if p["gm"] is not None else -999.0 for p in lp]
    fcs = [p["fc"] if p["fc"] is not None else 1e12 for p in lp]
    vout = spec["vout"]
    L = spec
    checks = [
        {"name": "regulation_full_load", "value": abs(tr["vout_full"] - vout) / vout, "limit": L["reg_tol"], "kind": "max", "unit": "fraction"},
        {"name": "regulation_half_load", "value": abs(tr["vout_half"] - vout) / vout, "limit": L["reg_tol"], "kind": "max", "unit": "fraction"},
        {"name": "output_ripple_pp", "value": tr["ripple_pp"], "limit": L["ripple_pp_max"], "kind": "max", "unit": "V"},
        {"name": "load_step_undershoot", "value": tr["undershoot"], "limit": L["dev_max"], "kind": "max", "unit": "V"},
        {"name": "load_release_overshoot", "value": tr["overshoot"], "limit": L["dev_max"], "kind": "max", "unit": "V"},
        {"name": "settling_time", "value": max(tr["settle_up"], tr["settle_down"]), "limit": L["settle_max"], "kind": "max", "unit": "s"},
        {"name": "startup_overshoot", "value": tr["startup_overshoot"], "limit": L["startup_overshoot_max"], "kind": "max", "unit": "V"},
        {"name": "phase_margin_worst", "value": min(pms), "limit": L["pm_min"], "kind": "min", "unit": "deg"},
        {"name": "gain_margin_worst", "value": min(gms), "limit": L["gm_min"], "kind": "min", "unit": "dB"},
        {"name": "crossover_below_fsw_fraction", "value": max(fcs) / fsw, "limit": L["fc_max_ratio"], "kind": "max", "unit": "fc/fsw"},
        {"name": "core_flux_peak", "value": b_pk, "limit": L["bsat_derate"] * bsat_t, "kind": "max", "unit": "T"},
        {"name": "winding_fill", "value": d0["ind"]["fill"], "limit": model.WINDOW_FILL_MAX, "kind": "max", "unit": "fraction"},
        {"name": "inductor_temp_rise", "value": dt_ind, "limit": L["dt_ind_max"], "kind": "max", "unit": "C"},
        {"name": "tj_high_side", "value": et["hs"]["tj"], "limit": L["tj_max"], "kind": "max", "unit": "C"},
        {"name": "tj_low_side", "value": et["ls"]["tj"], "limit": L["tj_max"], "kind": "max", "unit": "C"},
        {"name": "output_cap_ripple_current_use", "value": cap_util(d0["cout"], tr["icout_rms"]), "limit": 1.0, "kind": "max", "unit": "fraction"},
        {"name": "input_cap_ripple_current_use", "value": cap_util(d0["cin"], tr["icin_rms"]), "limit": 1.0, "kind": "max", "unit": "fraction"},
    ]
    for c in checks:
        if c.get("value") is None or not math.isfinite(float(c["value"])):
            c["margin"], c["pass"] = -1.0, False
        else:
            c["margin"] = round(margin(float(c["value"]), float(c["limit"]), c["kind"]), 9)
            c["pass"] = c["margin"] >= 0
    measured = {
        "vin": vin, "ta": ta, "theta": {k: theta[k] for k in ("dL", "dC", "dESR", "dRds", "dR", "dCc")},
        "vout_full": tr["vout_full"], "vout_half": tr["vout_half"], "efficiency": eff,
        "p_in": p_in, "p_out": tr["p_out"], "p_hs": et["hs"]["p_total"], "p_ls": et["ls"]["p_total"],
        "p_core": p_core, "p_cu": p_cu, "tj_hs": et["hs"]["tj"], "tj_ls": et["ls"]["tj"],
        "tj_runaway": et["hs"]["runaway"] or et["ls"]["runaway"], "b_peak": b_pk, "bsat_t": bsat_t,
        "il_peak": tr["il_peak"], "loop": lp,
    }
    return checks, measured


def _static_checks(spec: dict, d0: dict, design: dict) -> tuple[list[dict], dict]:
    ind = d0["ind"]
    fp = ind["footprint"] + d0["hs"]["footprint"] + d0["ls"]["footprint"] + d0["cout"]["footprint"] + d0["cin"]["footprint"]
    vout = spec["vout"]
    L = spec
    checks = [
        {"name": "output_cap_voltage_rating_ratio", "value": min(it["v"] for it in d0["cout"]["items"]) / vout,
         "limit": L["v_derate"], "kind": "min", "unit": "x"},
        {"name": "input_cap_voltage_rating_ratio", "value": min(it["v"] for it in d0["cin"]["items"]) / spec["vin_max"],
         "limit": L["v_derate"], "kind": "min", "unit": "x"},
        {"name": "fet_vds_rating_ratio", "value": min(d0["hs"]["vds"], d0["ls"]["vds"]) / spec["vin_max"],
         "limit": L["v_derate"], "kind": "min", "unit": "x"},
        {"name": "board_footprint", "value": fp, "limit": L["footprint_max"], "kind": "max", "unit": "mm^2"},
        {"name": "inductor_height", "value": spec["parts"]["cores"][ind["core"]]["height"], "limit": L["height_max"], "kind": "max", "unit": "mm"},
    ]
    for c in checks:
        c["margin"] = round(margin(float(c["value"]), float(c["limit"]), c["kind"]), 9)
        c["pass"] = c["margin"] >= 0
    return checks, {"footprint": fp, "bom_cost": quality.bom_cost(design, spec)}


def evaluate(spec: dict, d0: dict, design: dict, work: Path, skip_mc: bool = False) -> tuple[list[dict], dict, dict]:
    static_checks, static_meas = _static_checks(spec, d0, design)
    if not all(c["pass"] for c in static_checks):
        return static_checks, {"static": static_meas}, {"nominal_pass": False, "pvt_pass": False, "mc_pass": False}

    nominal, corners = pvt.nominal_point(spec), pvt.corners(spec)
    with ThreadPoolExecutor(max_workers=min(env_threads(), 5)) as ex:
        nom_f = ex.submit(_check_point, spec, d0, nominal, work, 2)
        cor_fs = [ex.submit(_check_point, spec, d0, c, work, 2) for c in corners]
        nom_checks, nom_meas = nom_f.result()
        cor_res = [f.result() for f in cor_fs]

    nom_eff = nom_meas["efficiency"]
    eff_check = {"name": "efficiency_full_load_vin_nom", "value": nom_eff, "limit": spec["eff_min"], "kind": "min", "unit": "fraction"}
    eff_check["margin"] = round(margin(nom_eff, spec["eff_min"], "min"), 9)
    eff_check["pass"] = eff_check["margin"] >= 0
    all_checks = list(static_checks) + [eff_check] + nom_checks
    for c, res in zip(corners, cor_res):
        for chk in res[0]:
            all_checks.append({**chk, "name": f"pvt_{c['name']}/{chk['name']}"})

    n_mc = int(spec.get("mc_samples", 500))
    floor = float(spec.get("mc_yield_floor", 0.95))
    allowed_fail = n_mc - math.ceil(floor * n_mc - 1e-9)
    mc_fail = 0
    mc_done = 0
    mc_records = []
    if not skip_mc and all(c["pass"] for c in all_checks):
        pts = pvt.mc_points(spec, n_mc)
        with ThreadPoolExecutor(max_workers=env_threads()) as ex:
            for start in range(0, n_mc, MC_CHUNK):
                chunk = pts[start:start + MC_CHUNK]
                for theta, (chk, meas) in zip(chunk, ex.map(lambda th: _check_point(spec, d0, th, work, 1), chunk)):
                    mc_done += 1
                    bad = [c["name"] for c in chk if not c["pass"]]
                    if bad:
                        mc_fail += 1
                    if bad or mc_done <= 5:
                        mc_records.append({"sample": theta["name"], "pass": not bad, "failed": bad,
                                           "efficiency": meas["efficiency"], "tj_hs": meas["tj_hs"], "tj_ls": meas["tj_ls"]})
                if mc_fail > allowed_fail:
                    break

    nom_pass = all(c["pass"] for c in static_checks) and eff_check["pass"] and all(
        c["pass"] for c in nom_checks)
    pvt_pass = nom_pass and all(c["pass"] for chk in cor_res for c in chk[0])
    mc_pass = pvt_pass and (skip_mc or (mc_done == n_mc and mc_fail <= allowed_fail))
    summary = {"nominal_pass": nom_pass, "pvt_pass": pvt_pass, "mc_pass": mc_pass,
               "mc_samples": n_mc, "mc_evaluated": mc_done, "mc_failures": mc_fail,
               "mc_allowed_failures": allowed_fail, "mc_yield": round((mc_done - mc_fail) / mc_done, 9) if mc_done else None,
               "mc_floor": floor, "mc_records": mc_records}
    measured = {"static": static_meas, "nominal": nom_meas, "pvt": {r[1]["name"]: r[1] for r in zip(corners, cor_res)}}
    return all_checks, measured, summary


def _verdict(out_dir: Path, spec: dict, checks: list[dict], measured: dict, summary: dict | None,
             design: dict | None, error: str | None, t0: float) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    passed = error is None and bool(checks) and all(c["pass"] for c in checks)
    q = None
    reward = 0.0
    if passed and design is not None:
        obj = quality.objectives({"checks": checks}, design, spec)
        q = quality.quality(obj, tuple(spec["reference_point"]))
        reward = quality.gap_closed(q, float(spec["q_ref"]), float(spec["q_best"]))
    worst = min((c["margin"] for c in checks), default=-1.0) if error is None else -1.0
    result = _round_tree({
        "family": FAMILY,
        "pass": passed,
        "reward": round(reward, 9),
        "score": round(reward, 9),
        "worst_margin": worst,
        "q": q,
        "q_ref": spec.get("q_ref"),
        "q_best": spec.get("q_best"),
        "reference_point": spec.get("reference_point"),
        "feasibility": summary,
        "checkerSandboxId": os.environ.get("CHECKER_SANDBOX_ID"),
        "error": error,
        "checks": checks,
        "measured": measured,
        "instance": spec.get("id"),
        "grade_seconds": round(time.time() - t0, 3),
    })
    (out_dir / "metrics.json").write_text(json.dumps(result, indent=2, default=float) + "\n")
    (out_dir / "reward.txt").write_text(f"{result['reward']:.9f}\n")
    print(f"[hwbench] family={FAMILY} pass={passed} reward={result['reward']} q={result['q']} "
          f"worst_margin={result['worst_margin']} error={error}")
    for c in checks:
        if not c["pass"]:
            print(f"FAIL {c['name']}: {c['value']} ({c['kind']} {c['limit']} {c.get('unit', '')})")
    return result


def grade(instance: dict, design_dir: Path, out_dir: Path, work: Path | None = None) -> dict:
    t0 = time.time()
    work = Path(work or tempfile.mkdtemp(prefix="hwb-powerv2-"))
    try:
        dj, cc = Path(design_dir) / "design.json", Path(design_dir) / "compensator.cir"
        if not dj.is_file() or not cc.is_file():
            raise DesignError("missing design/design.json or design/compensator.cir")
        try:
            design = json.loads(dj.read_text())
        except json.JSONDecodeError as exc:
            raise DesignError(f"design.json is not valid JSON: {exc}") from exc
        d0 = derive(instance, design, cc.read_text())
        checks, measured, summary = evaluate(instance, d0, design, work)
        return _verdict(out_dir, instance, checks, measured, summary, design, None, t0)
    except (DesignError, SolverError) as exc:
        kind = "design" if isinstance(exc, DesignError) else "solver"
        return _verdict(out_dir, instance, [], {}, None, None, f"{kind}: {exc}", t0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance", required=True)
    ap.add_argument("--design", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work")
    a = ap.parse_args()
    inst = json.loads(Path(a.instance).read_text())
    try:
        grade(inst, Path(a.design), Path(a.out), Path(a.work) if a.work else None)
    except Exception:
        traceback.print_exc()
        raise SystemExit(2)


if __name__ == "__main__":
    main()
