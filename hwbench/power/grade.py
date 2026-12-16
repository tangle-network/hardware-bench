"""DC-DC family grader. Reads only design/design.json and design/compensator.cir that the agent
produced, rebuilds every model from the task catalog, simulates in ngspice and checks the spec.

usage: python3 -m hwbench.power.grade --instance instance.json --design /app/design --out /logs/verifier
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..common import DesignError, SolverError, verdict
from . import catalog, model, sim

FAMILY = "dcdc"


def derive(spec: dict, design: dict, comp_text: str) -> dict:
    parts = spec["parts"]
    if not isinstance(design, dict):
        raise DesignError("design.json must be a JSON object")
    fsw = design.get("fsw_hz")
    if isinstance(fsw, bool) or not isinstance(fsw, (int, float)) or not spec["fsw_min"] <= fsw <= spec["fsw_max"]:
        raise DesignError(f"fsw_hz must be in [{spec['fsw_min']:g}, {spec['fsw_max']:g}], got {fsw!r}")
    for k in ("high_side", "low_side"):
        if design.get(k) not in parts["mosfets"]:
            raise DesignError(f"{k} {design.get(k)!r} is not in this task's catalog")
    ind = model.inductor(design, parts)
    return {
        "fsw": float(fsw),
        "ind": ind,
        "hs": parts["mosfets"][design["high_side"]],
        "ls": parts["mosfets"][design["low_side"]],
        "hs_id": design["high_side"], "ls_id": design["low_side"],
        "cout": model.cap_bank(design.get("output_caps"), parts, spec["vout"], "output_caps"),
        "cin": model.cap_bank(design.get("input_caps"), parts, spec["vin_max"], "input_caps"),
        "comp": model.compensator(comp_text),
    }


def evaluate(spec: dict, d: dict, work: Path) -> tuple[list[dict], dict]:
    """Run every simulation and return (checks, measured)."""
    vins = {"min": spec["vin_min"], "nom": spec["vin_nom"], "max": spec["vin_max"]}
    loop_pts = [(vk, il) for vk in ("min", "max") for il in (spec["iout"], spec["iout"] * 0.1)]
    with ThreadPoolExecutor(max_workers=7) as ex:
        tr_f = {k: ex.submit(sim.transient, spec, d, v, work, f"tran_{k}") for k, v in vins.items()}
        lp_f = [ex.submit(sim.loop_gain, spec, d, vins[vk], il, work, f"loop_{vk}_{i}")
                for i, (vk, il) in enumerate(loop_pts)]
        tr = {k: f.result() for k, f in tr_f.items()}
        lp = [f.result() for f in lp_f]

    ind, fsw, vout = d["ind"], d["fsw"], spec["vout"]
    nom = tr["nom"]
    vin = nom["vin"]
    # analytic losses not represented in the switching model (published in the instruction)
    p_core = model.core_loss(ind, fsw, nom["il_max_full"] - nom["il_min_full"])
    p_ac = ind["Rdc"] * (model.skin_factor(ind["wire_d"], fsw) - 1) * nom["il_ripple_rms"] ** 2
    drv = spec["driver"]
    p_sw = model.mosfet_switching_loss(d["hs"], vin, nom["il_min_full"], nom["il_max_full"], fsw,
                                       drv["vdrv"], drv["rdrv"])
    p_coss = 0.5 * (d["hs"]["coss"] + d["ls"]["coss"]) * vin ** 2 * fsw
    p_qrr = d["ls"]["qrr"] * vin * fsw
    p_gate = (d["hs"]["qg"] + d["ls"]["qg"]) * vin * fsw  # gate drive supplied from Vin through an LDO
    p_in = nom["p_in_sim"] + p_core + p_ac + p_sw + p_coss + p_qrr + p_gate
    eff = nom["p_out"] / p_in if p_in > 0 else 0.0

    p_cu = model.copper_loss(ind, nom["il_dc"], nom["il_ripple_rms"], fsw)
    dt_ind = (p_cu + p_core) * model.inductor_rth(ind)
    p_hs = nom["p_hs_sim"] + p_sw + p_coss + p_qrr
    p_ls = nom["p_ls_sim"]
    tj_hs = spec["ta"] + p_hs * d["hs"]["rth_ja"]
    tj_ls = spec["ta"] + p_ls * d["ls"]["rth_ja"]
    i_pk = max(t["il_peak"] for t in tr.values())
    b_pk = model.b_peak(ind, i_pk)
    bsat = spec["bsat_derate"] * catalog.MATERIALS[ind["material"]]["bsat_100c_t"]

    def worst(key, fn=max):
        return fn(t[key] for t in tr.values())

    # capacitor ripple-current share by ESR conductance; worst part utilisation
    def cap_util(bank, i_rms):
        g = sum(it["count"] / it["esr"] for it in bank["items"])
        return max((i_rms * (1 / it["esr"]) / g) / it["irms_each"] for it in bank["items"])

    cout_util = max(cap_util(d["cout"], t["icout_rms"]) for t in tr.values())
    cin_util = max(cap_util(d["cin"], t["icin_rms"]) for t in tr.values())
    v_ok_out = min(it["v"] for it in d["cout"]["items"]) / vout
    v_ok_in = min(it["v"] for it in d["cin"]["items"]) / spec["vin_max"]
    vds_ratio = min(d["hs"]["vds"], d["ls"]["vds"]) / max(worst("vsw_max"), spec["vin_max"])
    footprint = ind["footprint"] + d["hs"]["footprint"] + d["ls"]["footprint"] + d["cout"]["footprint"] + d["cin"]["footprint"]
    height = spec["parts"]["cores"][ind["core"]]["height"]
    reg = max(abs(t["vout_full"] - vout) / vout for t in tr.values())
    reg_half = max(abs(t["vout_half"] - vout) / vout for t in tr.values())

    pms = [p["pm"] if p["pm"] is not None else -999.0 for p in lp]
    gms = [p["gm"] if p["gm"] is not None else -999.0 for p in lp]
    fcs = [p["fc"] if p["fc"] is not None else 1e12 for p in lp]

    L = spec  # limits live on the spec
    checks = [
        {"name": "regulation_full_load", "value": reg, "limit": L["reg_tol"], "kind": "max", "unit": "fraction"},
        {"name": "regulation_half_load", "value": reg_half, "limit": L["reg_tol"], "kind": "max", "unit": "fraction"},
        {"name": "output_ripple_pp", "value": worst("ripple_pp"), "limit": L["ripple_pp_max"], "kind": "max", "unit": "V"},
        {"name": "load_step_undershoot", "value": worst("undershoot"), "limit": L["dev_max"], "kind": "max", "unit": "V"},
        {"name": "load_release_overshoot", "value": worst("overshoot"), "limit": L["dev_max"], "kind": "max", "unit": "V"},
        {"name": "settling_time", "value": max(worst("settle_up"), worst("settle_down")), "limit": L["settle_max"], "kind": "max", "unit": "s"},
        {"name": "startup_overshoot", "value": worst("startup_overshoot"), "limit": L["startup_overshoot_max"], "kind": "max", "unit": "V"},
        {"name": "efficiency_full_load_vin_nom", "value": eff, "limit": L["eff_min"], "kind": "min", "unit": "fraction"},
        {"name": "phase_margin_worst", "value": min(pms), "limit": L["pm_min"], "kind": "min", "unit": "deg"},
        {"name": "gain_margin_worst", "value": min(gms), "limit": L["gm_min"], "kind": "min", "unit": "dB"},
        {"name": "crossover_below_fsw_fraction", "value": max(fcs) / fsw, "limit": L["fc_max_ratio"], "kind": "max", "unit": "fc/fsw"},
        {"name": "core_flux_peak", "value": b_pk, "limit": bsat, "kind": "max", "unit": "T"},
        {"name": "winding_fill", "value": ind["fill"], "limit": model.WINDOW_FILL_MAX, "kind": "max", "unit": "fraction"},
        {"name": "inductor_temp_rise", "value": dt_ind, "limit": L["dt_ind_max"], "kind": "max", "unit": "C"},
        {"name": "tj_high_side", "value": tj_hs, "limit": L["tj_max"], "kind": "max", "unit": "C"},
        {"name": "tj_low_side", "value": tj_ls, "limit": L["tj_max"], "kind": "max", "unit": "C"},
        {"name": "output_cap_ripple_current_use", "value": cout_util, "limit": 1.0, "kind": "max", "unit": "fraction"},
        {"name": "input_cap_ripple_current_use", "value": cin_util, "limit": 1.0, "kind": "max", "unit": "fraction"},
        {"name": "output_cap_voltage_rating_ratio", "value": v_ok_out, "limit": L["v_derate"], "kind": "min", "unit": "x"},
        {"name": "input_cap_voltage_rating_ratio", "value": v_ok_in, "limit": L["v_derate"], "kind": "min", "unit": "x"},
        {"name": "fet_vds_rating_ratio", "value": vds_ratio, "limit": L["v_derate"], "kind": "min", "unit": "x"},
        {"name": "board_footprint", "value": footprint, "limit": L["footprint_max"], "kind": "max", "unit": "mm^2"},
        {"name": "inductor_height", "value": height, "limit": L["height_max"], "kind": "max", "unit": "mm"},
    ]
    measured = {
        "inductor": {k: ind[k] for k in ("core", "material", "turns", "strands", "gap_mm", "wire", "L", "Rdc", "fill")},
        "losses_vin_nom_full": {"p_out": nom["p_out"], "p_in_sim": nom["p_in_sim"], "core": p_core, "ac_copper": p_ac,
                                "hs_overlap": p_sw, "coss": p_coss, "qrr": p_qrr, "gate": p_gate, "p_in_total": p_in},
        "i_peak": i_pk, "b_peak": b_pk, "tj": {"hs": tj_hs, "ls": tj_ls},
        "dissipation_w": {"hs": p_hs, "ls": p_ls, "inductor": p_cu + p_core},
        "transient": tr, "loop": lp,
        "cout_eff_F": d["cout"]["C"], "cin_eff_F": d["cin"]["C"],
    }
    return checks, measured


def grade(instance: dict, design_dir: Path, out_dir: Path, work: Path | None = None) -> dict:
    t0 = time.time()
    work = Path(work or tempfile.mkdtemp(prefix="hwb-dcdc-"))
    try:
        dj = Path(design_dir) / "design.json"
        cc = Path(design_dir) / "compensator.cir"
        if not dj.is_file() or not cc.is_file():
            raise DesignError("missing design/design.json or design/compensator.cir")
        try:
            design = json.loads(dj.read_text())
        except json.JSONDecodeError as exc:
            raise DesignError(f"design.json is not valid JSON: {exc}") from exc
        d = derive(instance, design, cc.read_text())
        checks, measured = evaluate(instance, d, work)
        return verdict(out_dir, FAMILY, checks, measured, extra={"instance": instance["id"], "grade_seconds": round(time.time() - t0, 1)})
    except (DesignError, SolverError) as exc:
        kind = "design" if isinstance(exc, DesignError) else "solver"
        return verdict(out_dir, FAMILY, [], {}, error=f"{kind}: {exc}",
                       extra={"instance": instance.get("id"), "grade_seconds": round(time.time() - t0, 1)})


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
    except Exception:  # an unexpected grader fault must not be mistaken for a design failure
        traceback.print_exc()
        raise SystemExit(2)


if __name__ == "__main__":
    main()
