"""Physical models the DC-DC grader applies to a submitted design. Every formula here is
published verbatim in the task instruction, so a design can be checked by hand or in the agent's
own simulator. Nothing is taken from the agent's reported numbers."""
from __future__ import annotations

import math
import re

from ..common import DesignError, spice_number
from . import catalog

MU0 = 4e-7 * math.pi
RHO_CU_100C = 2.30e-8  # ohm*m at 100 C
WINDOW_FILL_MAX = 0.40  # copper+insulation area / window area
GAP_MAX_MM = 3.0


def inductor(design: dict, parts: dict) -> dict:
    """Inductance, DC resistance and limits of the wound inductor from core, turns, gap and wire."""
    ind = design.get("inductor") or {}
    core_id, wire_id = ind.get("core"), ind.get("wire")
    if core_id not in parts["cores"]:
        raise DesignError(f"inductor.core {core_id!r} is not in this task's catalog")
    if wire_id not in parts["wires"]:
        raise DesignError(f"inductor.wire {wire_id!r} is not in this task's catalog")
    core, wire = parts["cores"][core_id], parts["wires"][wire_id]
    mat = catalog.MATERIALS[core["material"]]
    n = _int(ind.get("turns"), "inductor.turns", 1, 200)
    strands = _int(ind.get("strands", 1), "inductor.strands", 1, 40)
    gap_mm = _num(ind.get("gap_mm"), "inductor.gap_mm", 0.0, GAP_MAX_MM)
    ae, le, hw = core["ae"] * 1e-6, core["le"] * 1e-3, core["hw"] * 1e-3
    lg = gap_mm * 1e-3
    # Fringing factor (McLyman): F = 1 + lg/sqrt(Ae) * ln(2*hw/lg).
    fringe = 1.0 + (lg / math.sqrt(ae)) * math.log(2 * hw / lg) if lg > 0 else 1.0
    reluct_len = lg + le / mat["mu_r"]
    l_h = MU0 * n * n * ae * fringe / reluct_len
    a_cu = strands * math.pi * (wire["d"] * 1e-3 / 2) ** 2
    rdc = RHO_CU_100C * n * core["mlt"] * 1e-3 / a_cu
    fill = n * strands * math.pi * (wire["d_ins"] / 2) ** 2 / core["aw"]
    return {
        "core": core_id, "material": core["material"], "turns": n, "strands": strands, "gap_mm": gap_mm,
        "wire": wire_id, "L": l_h, "fringe": fringe, "Rdc": rdc, "fill": fill,
        "ae": ae, "ve": core["ve"] * 1e-9, "reluct_len": reluct_len, "wire_d": wire["d"] * 1e-3,
        "footprint": core["footprint"], "cost": core["cost"],
    }


def b_peak(ind: dict, i_pk: float) -> float:
    """Peak flux density in the core (no fringing credit): B = mu0 * N * I / (lg + le/mu_r)."""
    return MU0 * ind["turns"] * abs(i_pk) / ind["reluct_len"]


def core_loss(ind: dict, fsw: float, ripple_pp: float) -> float:
    """Steinmetz core loss at 100 C for the ripple flux swing: Bac = L*dI/(2*N*Ae)."""
    mat = catalog.MATERIALS[ind["material"]]
    bac = ind["L"] * ripple_pp / (2 * ind["turns"] * ind["ae"])
    return mat["k"] * fsw ** mat["alpha"] * bac ** mat["beta"] * ind["ve"]


def skin_factor(d: float, fsw: float) -> float:
    """Rac/Rdc for the ripple current of a round strand: 1 when d <= 2*delta, else d/(4*delta) + 0.25."""
    delta = 0.075e-3 / math.sqrt(fsw / 1e6) * 1.0  # copper at 100 C: 75 um at 1 MHz
    return 1.0 if d <= 2 * delta else d / (4 * delta) + 0.25


def copper_loss(ind: dict, i_dc: float, i_ripple_rms: float, fsw: float) -> float:
    return ind["Rdc"] * (i_dc ** 2 + skin_factor(ind["wire_d"], fsw) * i_ripple_rms ** 2)


def inductor_rth(ind: dict) -> float:
    """Inductor surface-to-ambient thermal resistance, C/W: 53 * Ve[cm^3]^-0.54 (ferrite core rule)."""
    return 53.0 * (ind["ve"] * 1e6) ** -0.54


def mosfet_switching_loss(fet: dict, vin: float, i_on: float, i_off: float, fsw: float, vdrv: float,
                          rdrv: float) -> float:
    """Hard-switching overlap loss of the control FET: 0.5*Vin*I*(t_on + t_off)*fsw with
    t = (Qgd + Qgs/2) / Ig, Ig_on = (Vdrv - Vpl)/(Rdrv + Rg), Ig_off = Vpl/(Rdrv + Rg)."""
    qsw = fet["qgd"] + fet["qgs"] / 2
    ig_on = max(vdrv - fet["vpl"], 0.2) / (rdrv + fet["rg"])
    ig_off = fet["vpl"] / (rdrv + fet["rg"])
    return 0.5 * vin * fsw * (abs(i_on) * qsw / ig_on + abs(i_off) * qsw / ig_off)


def cap_bank(entries, parts: dict, vdc: float, where: str) -> dict:
    """Equivalent C (DC-bias derated), ESR, ESL of a parallel bank; per-part limits."""
    if not isinstance(entries, list) or not entries:
        raise DesignError(f"{where} must be a non-empty list of {{part, count}}")
    c_tot, g_esr, g_esl, fp, cost, items = 0.0, 0.0, 0.0, 0.0, 0.0, []
    for e in entries:
        pid = e.get("part") if isinstance(e, dict) else None
        if pid not in parts["caps"]:
            raise DesignError(f"{where}: part {pid!r} is not in this task's catalog")
        cnt = _int(e.get("count"), f"{where}.count", 1, 40)
        p = parts["caps"][pid]
        ceff = p["c"] * max(0.05, 1 - p["bias"] * vdc / p["v"])
        c_tot += cnt * ceff
        g_esr += cnt / p["esr"]
        g_esl += cnt / p["esl"]
        fp += cnt * p["footprint"]
        cost += cnt * p["cost"]
        items.append({"part": pid, "count": cnt, "ceff_each": ceff, "v": p["v"], "irms_each": p["irms"],
                      "esr": p["esr"]})
    return {"C": c_tot, "ESR": 1 / g_esr, "ESL": 1 / g_esl, "footprint": fp, "cost": cost, "items": items}


_ALLOWED_NODES = re.compile(r"^[a-z][a-z0-9_]{0,15}$")


def compensator(text: str) -> list[tuple[str, str, str, float]]:
    """Parse the feedback/compensation network: only R and C between named nodes.
    Ports: vout (sensed output), fb (error-amp inverting input), comp (error-amp output), 0 (ground)."""
    if not isinstance(text, str) or len(text) > 4000:
        raise DesignError("compensator must be a SPICE text block under 4000 characters")
    elems, names = [], set()
    for raw in text.splitlines():
        line = raw.split(";")[0].strip()
        if not line or line.startswith("*"):
            continue
        tok = line.split()
        if len(tok) != 4:
            raise DesignError(f"compensator line must be '<name> <n1> <n2> <value>': {raw!r}")
        name, n1, n2, val = tok[0].lower(), tok[1].lower(), tok[2].lower(), tok[3]
        if name[0] not in "rc" or not re.match(r"^[rc][a-z0-9_]{0,15}$", name):
            raise DesignError(f"compensator allows only R and C elements: {raw!r}")
        if name in names:
            raise DesignError(f"duplicate element name {name}")
        names.add(name)
        for n in (n1, n2):
            if n != "0" and not _ALLOWED_NODES.match(n):
                raise DesignError(f"bad node name {n!r}")
        if n1 == n2:
            raise DesignError(f"{name} is shorted to itself")
        v = spice_number(val)
        lo, hi = (1.0, 100e6) if name[0] == "r" else (1e-12, 10e-6)
        if not lo <= v <= hi:
            raise DesignError(f"{name}={val} outside allowed range [{lo:g}, {hi:g}]")
        elems.append((name, n1, n2, v))
    if not elems or len(elems) > 16:
        raise DesignError("compensator needs 1-16 elements")
    nodes = {n for e in elems for n in e[1:3]}
    for port in ("vout", "fb", "comp"):
        if port not in nodes:
            raise DesignError(f"compensator does not connect to port {port}")
    return elems


def _int(v, name, lo, hi) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v or not lo <= v <= hi:
        raise DesignError(f"{name} must be an integer in [{lo}, {hi}], got {v!r}")
    return int(v)


def _num(v, name, lo, hi) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise DesignError(f"{name} must be a number in [{lo}, {hi}], got {v!r}")
    return float(v)
