"""Chained converter job grader: power stage -> board copper -> board thermal.

Stage 1 grades the converter exactly as the DC-DC family does (ngspice), and yields each part's dissipation.
Stage 2 adds the board's DC copper loss along the power path. Stage 3 solves the board's temperature field in Elmer
with those losses as sources, and replaces the DC-DC family's fixed junction-to-ambient rating with junction
temperatures read from that field. Every stage runs on the agent's files only.

usage: python3 -m hwbench.chain.grade --instance instance.json --design /app/design --out /logs/verifier
"""
from __future__ import annotations

import argparse
import json
import math
import tempfile
import time
import traceback
from pathlib import Path

from ..common import DesignError, SolverError, verdict
from ..power import grade as power_grade
from . import board

FAMILY = "converter-board"
RHO_TRACE = 2.0e-8  # ohm m, copper at about 70 C
DROP = {"tj_high_side", "tj_low_side", "efficiency_full_load_vin_nom"}


def rth_jb(fet: dict) -> float:
    """Junction-to-board thermal resistance (C/W), from the package footprint (mm^2)."""
    return 33.0 / fet["footprint"]


def _num(v, name, lo, hi) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise DesignError(f"{name} must be a number in [{lo:g}, {hi:g}], got {v!r}")
    return float(v)


def parse_board(spec: dict, bj: dict, d: dict) -> dict:
    b = spec["board"]
    if not isinstance(bj, dict):
        raise DesignError("board.json must be a JSON object")
    layers = bj.get("layers")
    if layers not in b["layers_allowed"]:
        raise DesignError(f"layers must be one of {b['layers_allowed']}, got {layers!r}")
    oz = bj.get("copper_oz")
    if not isinstance(oz, list) or len(oz) != layers or any(x not in b["oz_allowed"] for x in oz):
        raise DesignError(f"copper_oz must list {layers} weights, each one of {b['oz_allowed']}")
    width = _num(bj.get("trace_width_mm"), "trace_width_mm", b["trace_width_min_mm"], b["trace_width_max_mm"])
    place = bj.get("placement") or {}
    vias = bj.get("vias") or {}
    sides = {"hs": math.sqrt(d["hs"]["footprint"]), "ls": math.sqrt(d["ls"]["footprint"]),
             "inductor": math.sqrt(d["ind"]["footprint"])}
    pads = {}
    for name, side in sides.items():
        p = place.get(name)
        if not isinstance(p, dict):
            raise DesignError(f"placement.{name} missing")
        pads[name] = {"x": _num(p.get("x"), f"placement.{name}.x", 0, b["W"]),
                      "y": _num(p.get("y"), f"placement.{name}.y", 0, b["H"]), "side": side}
    for name in ("hs", "ls"):
        n = vias.get(name, 0)
        if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n <= b["via_max_per_pad"]:
            raise DesignError(f"vias.{name} must be an integer in [0, {b['via_max_per_pad']}]")
        pads[name]["vias"] = n
    m = b["mcu"]
    pads["mcu"] = {"x": m["x"], "y": m["y"], "side": m["side"]}
    gap = b["keepout_mm"]
    for n, p in pads.items():
        h = p["side"] / 2
        if p["x"] - h < gap or p["y"] - h < gap or p["x"] + h > b["W"] - gap or p["y"] + h > b["H"] - gap:
            raise DesignError(f"{n} pad is within {gap} mm of the board edge or outside the board")
    names = list(pads)
    for i, a in enumerate(names):
        for c in names[i + 1:]:
            pa, pc = pads[a], pads[c]
            reach = (pa["side"] + pc["side"]) / 2 + gap
            if abs(pa["x"] - pc["x"]) < reach and abs(pa["y"] - pc["y"]) < reach:
                raise DesignError(f"{a} and {c} pads are closer than {gap} mm edge to edge")
    cost = sum(oz) * b["cost_per_oz_layer"] + (pads["hs"]["vias"] + pads["ls"]["vias"]) * b["cost_per_via"]
    return {"layers": layers, "oz": oz, "width": width, "pads": pads, "cost": cost}


def path_loss(spec: dict, bd: dict) -> tuple[float, dict]:
    """DC copper loss of the three power-path traces on the top layer (Manhattan routes between pad centres)."""
    b, p = spec["board"], bd["pads"]
    t_cu = bd["oz"][0] * board.OZ_MM * 1e-3
    w = bd["width"] * 1e-3

    def man(a, c):
        return (abs(a["x"] - c["x"]) + abs(a["y"] - c["y"])) * 1e-3

    sw = {"x": (p["hs"]["x"] + p["ls"]["x"]) / 2, "y": (p["hs"]["y"] + p["ls"]["y"]) / 2}
    i_out = spec["iout"]
    i_in = i_out * spec["vout"] / spec["vin_nom"]
    legs = {"input_to_hs": (man(b["in_terminal"], p["hs"]), i_in),
            "switch_node_to_inductor": (man(sw, p["inductor"]), i_out),
            "inductor_to_output": (man(p["inductor"], b["out_terminal"]), i_out)}
    loss = {k: RHO_TRACE * length / (w * t_cu) * i ** 2 for k, (length, i) in legs.items()}
    return sum(loss.values()), loss


def grade(instance: dict, design_dir: Path, out_dir: Path, work: Path | None = None) -> dict:
    t0 = time.time()
    work = Path(work or tempfile.mkdtemp(prefix="hwb-chain-"))
    extra = {"instance": instance.get("id")}
    try:
        dd = Path(design_dir)
        files = [dd / "design.json", dd / "compensator.cir", dd / "board.json"]
        if not all(f.is_file() for f in files):
            raise DesignError("missing design/design.json, design/compensator.cir or design/board.json")
        try:
            design, bj = json.loads(files[0].read_text()), json.loads(files[2].read_text())
        except json.JSONDecodeError as exc:
            raise DesignError(f"invalid JSON: {exc}") from exc
        d = power_grade.derive(instance, design, files[1].read_text())
        bd = parse_board(instance, bj, d)
        # stage 1: converter
        checks, measured = power_grade.evaluate(instance, d, work / "power")
        checks = [c for c in checks if c["name"] not in DROP]
        diss = measured["dissipation_w"]
        lo = measured["losses_vin_nom_full"]
        # stage 2: board copper
        p_trace, legs = path_loss(instance, bd)
        eff = lo["p_out"] / (lo["p_in_total"] + p_trace)
        # stage 3: board thermal
        b = instance["board"]
        parts = {k: dict(v) for k, v in bd["pads"].items()}
        parts["hs"]["power"] = diss["hs"]
        parts["ls"]["power"] = diss["ls"]
        parts["inductor"]["power"] = b["inductor_board_fraction"] * diss["inductor"] + p_trace
        parts["mcu"]["power"] = b["mcu"]["power"]
        th = board.solve(work / "board", W=b["W"], H=b["H"], copper_oz=bd["oz"], parts=parts,
                         h_top=b["h_top"], h_bottom=b["h_bottom"], ta=instance["ta"], mesh_mm=b["mesh_mm"])
        tj_hs = th["parts"]["hs"] + diss["hs"] * rth_jb(d["hs"])
        tj_ls = th["parts"]["ls"] + diss["ls"] * rth_jb(d["ls"])
        checks += [
            {"name": "efficiency_with_board_copper", "value": eff, "limit": instance["eff_min"], "kind": "min", "unit": "fraction"},
            {"name": "tj_high_side_on_board", "value": tj_hs, "limit": instance["tj_max"], "kind": "max", "unit": "C"},
            {"name": "tj_low_side_on_board", "value": tj_ls, "limit": instance["tj_max"], "kind": "max", "unit": "C"},
            {"name": "mcu_pad_temperature", "value": th["parts"]["mcu"], "limit": b["mcu"]["t_max"], "kind": "max", "unit": "C"},
            {"name": "board_copper_cost", "value": bd["cost"], "limit": b["copper_cost_max"], "kind": "max", "unit": "USD"},
        ]
        measured["board"] = {"trace_loss_w": legs, "pad_temps_c": th["parts"], "board_max_c": th["board_max"],
                             "k_xy": th["k_xy"], "copper_cost": bd["cost"], "tj": {"hs": tj_hs, "ls": tj_ls}}
        measured.pop("transient", None)
        extra["grade_seconds"] = round(time.time() - t0, 1)
        return verdict(out_dir, FAMILY, checks, measured, extra=extra)
    except (DesignError, SolverError) as exc:
        kind = "design" if isinstance(exc, DesignError) else "solver"
        extra["grade_seconds"] = round(time.time() - t0, 1)
        return verdict(out_dir, FAMILY, [], {}, error=f"{kind}: {exc}", extra=extra)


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
