#!/usr/bin/env python3
"""The prototype table: per frozen wave-1 DC-DC instance, the reference's quality, the best known the search found, and
each passing wave-1 agent design's gap closed, with the search budget. No solver: it reads search outputs and the
board's recorded grades.

usage: python3 research/prototype/table.py --search <dir with <id>/final.json> --instances research/wave1-dcdc-instances
       --designs research/wave1-dcdc-designs --out <dir> [--regrade <dir with <key>.json>] [--sha256 <path>]
Writes <out>/table.md, table.json, table.csv; prints the markdown. --regrade, when given, takes each agent design's
values from this toolchain's re-grade of it (research/prototype/regrade_wave1.py) and says whether it matched the board.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import quality  # noqa: E402

SETUP = {"agent-runtime-graph-opus-5-5": "graph+Opus 5.5", "braid-claude-opus-5-5": "Braid+Opus 5.5",
         "claude-code-opus-5-5": "Claude Code+Opus 5.5", "codex-gpt-6-3-astra": "Codex+gpt-6.3-astra"}


def load_design(att: Path) -> dict:
    with tarfile.open(att / "candidate", mode="r:gz") as t:
        for m in t.getmembers():
            if m.name.endswith("design.json"):
                return json.load(t.extractfile(m))
    raise FileNotFoundError(f"{att}: no design.json in candidate")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--search", required=True)
    ap.add_argument("--instances", required=True)
    ap.add_argument("--designs", required=True)
    ap.add_argument("--regrade")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows, per = [], []
    for inst_path in sorted(Path(a.instances).glob("*/instance.json")):
        iid = inst_path.parent.name
        spec = json.loads(inst_path.read_text())
        ref_design = json.loads((inst_path.parent / "reference/design.json").read_text())
        rp = quality.reference_point(spec, ref_design)
        row = {"id": iid, "tier": spec["tier"], "vin": spec["vin_nom"], "vout": spec["vout"], "iout": spec["iout"],
               "reference_point": rp, "agents": []}
        fin = Path(a.search) / iid / "final.json"
        if fin.is_file():
            s = json.loads(fin.read_text())["summary"]
            row.update(search_found=True, q_ref=s["reference"]["q"], q_best=s["best"]["q"], ref_obj=s["reference"]["objectives"],
                       best_obj=s["best"]["objectives"], front_hv=s["best"]["front_hypervolume"], front=s["front"],
                       feasible=s["feasible"], evaluations=s["evaluations"], budget=s["budget"], stage=s["stage_reached"],
                       ngspice_runs=s["ngspice_runs"], core_seconds=s["core_seconds"], wall_seconds=s["wall_seconds"],
                       regrade=s["final_regrade"], stopped=s.get("stopped"), seed=s["seed"], pop=s["pop"], generations=s["generations"])
        else:
            row.update(search_found=False)
        for att in sorted(Path(a.designs).glob(f"{iid}__*__r*/*/")):
            meta = att.parent.name.split("__")
            rec = json.loads((att / "grade.json").read_text())
            g = rec["report"]["./verifier/metrics.json"]
            design = load_design(att)
            entry = {"setup": meta[1], "rep": meta[2], "attempt": att.name[:8], "recorded_pass": g["pass"]}
            rg = Path(a.regrade) / f"{att.parent.name}__{att.name}.json" if a.regrade else None
            if rg and rg.is_file():
                r = json.loads(rg.read_text())
                entry.update(regrade_pass=r["pass"], regrade_identical=r["identical"])
                if r["pass"]:
                    g = r["result"]
            if g["pass"] and not g["error"]:
                obj = quality.objectives(g, design, spec)
                q = quality.quality(obj, rp)
                entry.update(obj=obj, q=q, gap=quality.gap_closed(q, row.get("q_ref", 0.0), row.get("q_best", 0.0)) if row.get("search_found") else None)
            row["agents"].append(entry)
        passing = [e for e in row["agents"] if "q" in e]
        row["n_agents"], row["n_pass"] = len(row["agents"]), len(passing)
        if row.get("search_found") and passing:
            gaps = [e["gap"] for e in passing if e["gap"] is not None]
            row["best_agent_gap"] = max(gaps) if gaps else None
            row["best_agent_q"] = max(e["q"] for e in passing)
        rows.append(row)

    def f(x, d=4):
        return "-" if x is None else f"{x:.{d}f}"

    md = ["# Power DSE prototype: wave-1 agent designs against a searched best known", "",
          "Quality Q is a feasible design's single-point hypervolume over (full-load efficiency, board footprint, BOM cost) "
          "against the instance's reference point (eff_min, footprint_max, (1 + tier slack) x reference BOM cost). Gap closed "
          "= (Q_agent - Q_ref) / (Q_best - Q_ref). Feasibility and the two measured objectives are the existing grader's.", "",
          "| Instance | Tier | Agents passing | eff_ref / fp_ref / cost_ref | eff_best / fp_best / cost_best | Q_ref | Q_best | front HV | best agent gap | agents with gap >= 0.9 | evaluations (stage 1+2) | core-h | wall-h |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r.get("search_found"):
            ro, bo = r["ref_obj"], r["best_obj"]
            md.append(f"| {r['id']} | {r['tier']} | {r['n_pass']}/{r['n_agents']} | {ro[0]:.4f} / {ro[1]:.0f} / {ro[2]:.2f} | "
                      f"{bo[0]:.4f} / {bo[1]:.0f} / {bo[2]:.2f} | {r['q_ref']:.3g} | {r['q_best']:.3g} | {r['front_hv']:.3g} | "
                      f"{f(r.get('best_agent_gap'), 3)} | {sum(1 for e in r['agents'] if e.get('gap') is not None and e['gap'] >= 0.9)} | "
                      f"{r['evaluations']} ({r['stage'].get('1', 0)}+{r['stage'].get('2', 0)}) | {r['core_seconds'] / 3600:.1f} | {r['wall_seconds'] / 3600:.1f} |")
        else:
            md.append(f"| {r['id']} | {r['tier']} | {r['n_pass']}/{r['n_agents']} | - | - | - | no search result | - | - | - | - | - | - |")
    md += ["", "## Each passing agent design", "",
           "| Instance | Setup | rep | attempt | efficiency | footprint mm^2 | BOM cost USD | Q | gap closed |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        for e in r["agents"]:
            if "q" in e:
                o = e["obj"]
                md.append(f"| {r['id']} | {SETUP.get(e['setup'], e['setup'])} | {e['rep']} | {e['attempt']} | {o[0]:.4f} | {o[1]:.0f} | {o[2]:.2f} | "
                          f"{e['q']:.3g} | {f(e.get('gap'), 3)} |")
    found = [r for r in rows if r.get("search_found")]
    with_pass = [r for r in found if r.get("best_agent_gap") is not None]
    if found:
        md += ["", "## Reading", "",
               f"- Instances searched: {len(found)}; with a passing agent design to place: {len(with_pass)}.",
               f"- Instances where some agent design reaches gap closed >= 0.9: {sum(1 for r in with_pass if r['best_agent_gap'] >= 0.9)} of {len(with_pass)}.",
               f"- Instances where the search found nothing better than the reference (gap undefined): {sum(1 for r in found if r['q_best'] <= r['q_ref'])}.",
               f"- Median over instances of the best agent design's gap closed: "
               f"{sorted(r['best_agent_gap'] for r in with_pass)[len(with_pass) // 2] if with_pass else float('nan'):.3f}."]
    (out / "table.md").write_text("\n".join(md) + "\n")
    (out / "table.json").write_text(json.dumps({"instances": rows}, indent=1, default=float) + "\n")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["instance", "tier", "setup", "rep", "attempt", "pass", "efficiency", "footprint_mm2", "bom_cost_usd", "Q", "gap_closed",
                "Q_ref", "Q_best", "evaluations", "core_seconds", "wall_seconds"])
    for r in rows:
        for e in r["agents"]:
            o = e.get("obj") or (None, None, None)
            w.writerow([r["id"], r["tier"], e["setup"], e["rep"], e["attempt"], int("q" in e), o[0], o[1], o[2], e.get("q"), e.get("gap"),
                        r.get("q_ref"), r.get("q_best"), r.get("evaluations"), r.get("core_seconds"), r.get("wall_seconds")])
    (out / "table.csv").write_text(buf.getvalue())
    print("\n".join(md))


if __name__ == "__main__":
    main()
