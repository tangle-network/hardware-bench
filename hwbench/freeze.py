"""Family manifests, freeze receipts and held-out draw receipts.

Flow (harness-climb, 16 Dec):
  1. manifest  - one JSON per family: generator/grader modules, git commit, code digest, toolchain manifest digest,
                 seed spaces, tier rule.
  2. freeze    - binds the climber's policy/config digest, the family manifests, the drand chain (hash, public key,
                 scheme, period, genesis), a precommitted beacon time strictly after the freeze, the per-tier counts and
                 the duplicate policy. Its sha256 is the freeze id. Nothing held out is generated before this exists.
  3. draw      - after the beacon time: takes the first drand round whose time is strictly after the precommitted time,
                 checks the chain info still matches the freeze, derives randomness = sha256(signature) (what drand
                 defines as the round's randomness), and draws seeds by counter:
                   seed_i = HELDOUT_BASE + int(sha256(freeze_id | randomness | i)) mod HELDOUT_SPAN
                 rejecting, deterministically and in counter order, a seed already drawn (duplicate policy "reject"),
                 a seed in the dev range, or one whose tier stratum is already full. Anyone can recompute the seeds from
                 the receipt; nobody could know them before the beacon round existed.
                 The BLS signature is recorded for verification with drand's own tools; this module does not verify it.

usage:
  python3 -m hwbench.freeze manifest --family converter-board --out manifests/converter-board.json
  python3 -m hwbench.freeze freeze --manifest manifests/converter-board.json --policy-digest <sha256> \
      --counts easy=4,medium=8,hard=8 --beacon-delay-s 600 --out freeze.json
  python3 -m hwbench.freeze draw --freeze freeze.json --out draw.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
import urllib.request
from pathlib import Path

from .common import sha256_tree

ROOT = Path(__file__).resolve().parent.parent
HELDOUT_BASE = 1_000_000
HELDOUT_SPAN = 9_000_000
DEV_SEEDS = [1, 999]
TIERS = ("easy", "medium", "medium", "hard", "hard")  # tier = TIERS[seed % 5], as power/generate.py tier_for
DRAND_URL = "https://api.drand.sh"
DRAND_CHAIN = "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"  # quicknet
FAMILIES = {
    "dcdc": {"package": "power", "deps": ["power"]},
    "converter-board": {"package": "chain", "deps": ["chain", "power"]},
    "thermal": {"package": "thermal", "deps": ["thermal"]},
    "rf": {"package": "rf", "deps": ["rf"]},
}


def _canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def _digest(obj) -> str:
    return hashlib.sha256(_canon(obj)).hexdigest()


def tier_for(seed: int) -> str:
    return TIERS[seed % 5]


def code_digest(family: str) -> dict:
    pk = ROOT / "hwbench"
    parts = {f: hashlib.sha256((pk / f).read_bytes()).hexdigest() for f in ("__init__.py", "common.py", "harbor.py")}
    for dep in FAMILIES[family]["deps"]:
        parts[dep + "/"] = sha256_tree(pk / dep)
    return {"files": parts, "sha256": _digest(parts)}


def toolchain_digest() -> dict:
    tc = ROOT / "images" / "toolchain"
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(tc.iterdir()) if p.is_file()}
    return {"build_inputs": files, "sha256": _digest(files),
            "note": "the image's /opt/hwbench/manifest.sha256 from a proven build is added at freeze with --image-manifest"}


def manifest(family: str) -> dict:
    fam = FAMILIES[family]
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "hwbench", "images"],
                                capture_output=True, text=True).stdout.strip())
    return {"family": family, "package": f"hwbench.{fam['package']}",
            "generator": f"hwbench.{fam['package']}.generate", "grader": f"hwbench.{fam['package']}.grade",
            "git_commit": commit, "git_dirty": dirty, "code": code_digest(family), "toolchain": toolchain_digest(),
            "dev_seeds": DEV_SEEDS, "heldout_seeds": [HELDOUT_BASE, HELDOUT_BASE + HELDOUT_SPAN - 1],
            "tier_rule": "TIERS[seed % 5], TIERS = easy, medium, medium, hard, hard"}


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.loads(r.read())


def chain_info() -> dict:
    info = _get(f"{DRAND_URL}/{DRAND_CHAIN}/info")
    if info.get("hash") != DRAND_CHAIN:
        raise SystemExit(f"drand info hash {info.get('hash')} != pinned {DRAND_CHAIN}")
    return {"chain_hash": info["hash"], "public_key": info["public_key"], "scheme": info["schemeID"],
            "period_s": info["period"], "genesis_time": info["genesis_time"], "url": DRAND_URL}


def first_round_after(chain: dict, t: float) -> int:
    """Round r is published at genesis + (r - 1) * period; return the first r with that time strictly after t."""
    k = int((t - chain["genesis_time"]) // chain["period_s"])
    r = k + 1
    while chain["genesis_time"] + (r - 1) * chain["period_s"] <= t:
        r += 1
    return r


def freeze(manifests: list[dict], policy_digest: str, counts: dict[str, int], beacon_delay_s: int,
           image_manifest_sha256: str | None) -> dict:
    for m in manifests:
        if m["git_dirty"]:
            raise SystemExit(f"{m['family']}: manifest taken from a dirty tree; commit first")
    now = time.time()
    chain = chain_info()
    beacon_time = int(now) + beacon_delay_s
    body = {
        "kind": "hwbench-freeze/1",
        "frozen_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "policy_config_digest": policy_digest,
        "families": manifests,
        "image_manifest_sha256": image_manifest_sha256,
        "beacon": {**chain, "precommitted_time": beacon_time,
                   "precommitted_time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(beacon_time)),
                   "round": first_round_after(chain, beacon_time),
                   "rule": "first round whose publication time is strictly after precommitted_time"},
        "draw": {"counts_by_tier": counts, "total": sum(counts.values()),
                 "seed_rule": f"seed_i = {HELDOUT_BASE} + int(sha256(freeze_id|randomness|i), 16) mod {HELDOUT_SPAN}, i = 0, 1, ...",
                 "duplicate_policy": "reject a seed already drawn; reject a seed whose tier stratum is full; continue the counter",
                 "tier_rule": manifests[0]["tier_rule"]},
        "custody": {"heldout_root": "/mnt/traces/hardware-bench/heldout/<freeze_id>/ on drew-gtr-pro",
                    "withheld_from_optimizer": ["generator", "grader", "reference designs", "seeds", "instances"],
                    "custodian": "hardware-bench lane"},
    }
    return {"freeze_id": _digest(body), "freeze": body}


def draw(fz: dict) -> dict:
    body = fz["freeze"]
    if _digest(body) != fz["freeze_id"]:
        raise SystemExit("freeze body does not match its freeze_id")
    b = body["beacon"]
    if time.time() <= b["precommitted_time"]:
        raise SystemExit(f"too early: the beacon time is {b['precommitted_time_utc']}")
    chain = chain_info()
    for k in ("chain_hash", "public_key", "scheme", "period_s", "genesis_time"):
        if chain[k] != b[k]:
            raise SystemExit(f"drand chain {k} changed since the freeze")
    rnd = _get(f"{DRAND_URL}/{DRAND_CHAIN}/public/{b['round']}")
    if int(rnd["round"]) != b["round"]:
        raise SystemExit("drand returned a different round")
    randomness = hashlib.sha256(bytes.fromhex(rnd["signature"])).hexdigest()
    if rnd.get("randomness") and rnd["randomness"] != randomness:
        raise SystemExit("drand randomness is not sha256(signature)")
    need = dict(body["draw"]["counts_by_tier"])
    seeds, rejected, i = [], [], 0
    while any(v > 0 for v in need.values()):
        h = hashlib.sha256(f"{fz['freeze_id']}|{randomness}|{i}".encode()).hexdigest()
        s = HELDOUT_BASE + int(h, 16) % HELDOUT_SPAN
        t = tier_for(s)
        if s in seeds:
            rejected.append({"i": i, "seed": s, "why": "duplicate"})
        elif need.get(t, 0) <= 0:
            rejected.append({"i": i, "seed": s, "why": f"tier {t} full"})
        else:
            seeds.append(s)
            need[t] -= 1
        i += 1
        if i > 100_000:
            raise SystemExit("draw did not fill its strata")
    return {"kind": "hwbench-draw/1", "freeze_id": fz["freeze_id"], "round": b["round"], "signature": rnd["signature"],
            "randomness": randomness, "counter_end": i, "seeds": [{"seed": s, "tier": tier_for(s)} for s in seeds],
            "rejected": rejected, "drawn_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("manifest")
    m.add_argument("--family", required=True, choices=sorted(FAMILIES))
    m.add_argument("--out", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("--manifest", action="append", required=True)
    f.add_argument("--policy-digest", required=True)
    f.add_argument("--counts", required=True, help="easy=4,medium=8,hard=8")
    f.add_argument("--beacon-delay-s", type=int, default=600)
    f.add_argument("--image-manifest", help="the proven image's manifest.sha256 value")
    f.add_argument("--out", required=True)
    d = sub.add_parser("draw")
    d.add_argument("--freeze", required=True)
    d.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.cmd == "manifest":
        out = manifest(a.family)
    elif a.cmd == "freeze":
        counts = {k: int(v) for k, v in (p.split("=") for p in a.counts.split(","))}
        if set(counts) - {"easy", "medium", "hard"}:
            raise SystemExit("counts use the tiers easy, medium, hard")
        out = freeze([json.loads(Path(p).read_text()) for p in a.manifest], a.policy_digest, counts,
                     a.beacon_delay_s, a.image_manifest)
    else:
        out = draw(json.loads(Path(a.freeze).read_text()))
    p = Path(a.out)
    if p.exists():
        raise SystemExit(f"{p} exists; receipts are append-only, never overwritten")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2) + "\n")
    print(f"wrote {p}" + (f" freeze_id={out['freeze_id']}" if "freeze_id" in out else ""))


if __name__ == "__main__":
    main()
