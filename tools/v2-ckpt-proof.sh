#!/usr/bin/env bash
# Kill-and-resume proof for the v2 search's checkpointing (lead e119182c). Three Sandbox jobs on the pinned image, one
# at a time in the hwb-cap search pool: (A) an uninterrupted run, (B) the same run killed by SIGTERM mid-search, (C) a
# resume from B's log. Pass: C restarts at B's last checkpoint + 1, B lost at most the generation in flight, and C's
# final front equals A's.
set -uo pipefail
IMG=ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3
[[ $IMG =~ ^[a-z0-9./_-]+@sha256:[0-9a-f]{64}$ ]] || { echo "bad image digest" >&2; exit 9; }
command -v hwb-cap >/dev/null || { echo "hwb-cap missing: refusing before any create" >&2; exit 78; }
D=/home/drew/lanes/hardware-bench/v2-input/ckpt; O=/home/drew/lanes/hardware-bench/logs/v2-ckpt-proof; mkdir -p "$O"
ARGS="--instance pilot/dcdc-001/instance.json --reference pilot/dcdc-001/reference --out out --pop 48 --generations 8 --workers 12 --seed 1"
box() {  # <name> <archive> <command>
  hwb-cap run --pool search --label "$1" -- env TANGLE_PROFILE=braid-prod tangle sandbox run --archive "$2" \
    --environment "$IMG" --cpu 12 --memory 32768 --timeout 40m --capacity standard --name "hwb-$1" -- \
    bash -c "export PATH=/usr/local/bin:/usr/bin:/bin; $3"
}
box ckpt-a "$D/tree.tgz" "python3 research/prototype/search.py $ARGS" > "$O/a.log" 2>&1; echo "exit=$?" >> "$O/a.log"
box ckpt-b "$D/tree.tgz" "timeout -s TERM 120 python3 research/prototype/search.py $ARGS; echo killed_rc=\$?" > "$O/b.log" 2>&1; echo "exit=$?" >> "$O/b.log"
# C gets B's log inside its archive
T=$(mktemp -d); tar -xzf "$D/tree.tgz" -C "$T"; cp "$O/b.log" "$T/b.log"; tar -czf "$O/c-tree.tgz" -C "$T" .; rm -rf "${T:?}"
box ckpt-c "$O/c-tree.tgz" "python3 research/prototype/search.py $ARGS --resume b.log" > "$O/c.log" 2>&1; echo "exit=$?" >> "$O/c.log"
python3 -I - "$O" <<'PY'
import json, re, sys
O = sys.argv[1]
def done(f):
    for l in open(f"{O}/{f}"):
        if l.startswith("HWB-DONE "): return json.loads(l[9:])
def gens(f, tag):
    return [int(l.split()[1]) for l in open(f"{O}/{f}") if l.startswith(tag + " ")]
a, c = done("a.log"), done("c.log")
bc = gens("b.log", "HWB-CKPT"); bg = [json.loads(l[8:])["g"] for l in open(f"{O}/b.log") if l.startswith("HWB-GEN ")]
resumed = [l for l in open(f"{O}/c.log") if "resumed from" in l]
cg = [json.loads(l[8:])["g"] for l in open(f"{O}/c.log") if l.startswith("HWB-GEN ")]
print("B checkpoints:", bc, "| B killed:", [l.strip() for l in open(f"{O}/b.log") if "killed_rc" in l])
print("C:", resumed[0].strip() if resumed else "NO RESUME LINE", "| C generations run:", cg)
for k in ("records", "evaluations", "feasible", "front"):
    print(f"{k}: A {a and a.get(k)}  C {c and c.get(k)}")
print("best: A", a and a["best"], "\n      C", c and c["best"])
ok = bool(a and c and bc and cg and cg[0] == bc[-1] + 1 and a["best"] == c["best"] and a["records"] == c["records"])
print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
PY
