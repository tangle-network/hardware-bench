#!/usr/bin/env bash
# Inside a toolchain (tools/sandbox-run.sh for the pinned one, tools/sandbox-native.sh for the box's own, development only):
#   1. regenerate the frozen wave-1 DC-DC instances from their seeds and prove they are the frozen tasks: each exported
#      task's tree digest must equal the one in board/wave1b-20261216T114115Z/tasks.json
#   2. re-grade every wave-1 agent design here and compare it, value for value, with the grade the board recorded
#      (research/prototype/regrade_wave1.py); also measures what one grade costs, for the search's budget
# usage: <work dir under the repo root> [jobs for the regrade]
set -uo pipefail
cd "$(dirname "$0")/.."
IMAGE=ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3
log() { echo "[instances $(date -u +%H:%M:%S)] $*"; }
W="$1"; JOBS="${2:-2}"
rm -rf "$W"; mkdir -p "$W/build" "$W/tasks" "$W/instances" "$W/regrade"
log "ngspice $(command -v ngspice) $(ngspice -v 2>&1 | grep -m1 -o 'ngspice-[0-9]*') python3 $(python3 -c 'import sys; print(sys.version.split()[0])') HOME=$HOME threads=$HWBENCH_THREADS OMP=${OMP_NUM_THREADS:-unset}"
log "generate seeds 1-14 (3 at a time)"
seq 1 14 | xargs -P 3 -I{} sh -c "python3 -m hwbench.power.generate --seeds {} --out '$W/build' --work /tmp/hwb-gen-{} > '$W/gen-{}.log' 2>&1; rm -rf /tmp/hwb-gen-{}"
python3 -m hwbench.power.harbor_export --built "$W/build" --out "$W/tasks" --image "$IMAGE" 2>&1 | tail -2
python3 - "$W" <<'EOF'
import hashlib, json, shutil, sys
from pathlib import Path
w = Path(sys.argv[1])
def tree_digest(root):
    h = hashlib.sha256()
    for p in sorted(x for x in root.rglob("*") if x.is_file()):
        h.update(str(p.relative_to(root)).encode() + b"\0" + hashlib.sha256(p.read_bytes()).hexdigest().encode() + b"\n")
    return h.hexdigest()
frozen = {t["id"]: t for t in json.loads(Path("board/wave1b-20261216T114115Z/tasks.json").read_text())["tasks"] if t["family"] == "dcdc"}
mine = {p.name: p for p in (w / "tasks").iterdir() if p.is_dir()}
same = 0
for iid in sorted(frozen):
    d = tree_digest(mine[iid]) if iid in mine else None
    ok = d == frozen[iid]["sha256"]
    same += ok
    print(f"frozen-task {iid} tree={'same' if ok else 'DIFFERS'} frozen={frozen[iid]['sha256'][:16]} generated={str(d)[:16]}")
    if ok:
        shutil.copy(mine[iid] / "tests/instance.json", w / "instances" / f"{iid}.json")
print(f"frozen-tasks identical {same}/{len(frozen)}; extra generated: {sorted(set(mine) - set(frozen))}")
for p in sorted((w / "build").glob("dcdc-*")):
    if p.name in frozen and not (w / "instances" / f"{p.name}.json").exists():
        shutil.copy(p / "instance.json", w / "instances" / f"{p.name}.json")   # kept, labelled DIFFERS above
EOF
log "regrade the 100 wave-1 agent designs ($JOBS at a time)"
python3 research/prototype/regrade_wave1.py --instances "$W/instances" --designs research/wave1-dcdc-designs \
  --out "$W/regrade" --jobs "$JOBS" --log "$W/regrade.log" 2>&1 | grep -E '^regrade' | cut -c1-330
rc=${PIPESTATUS[0]}
log "regrade exit $rc"
exit $rc
