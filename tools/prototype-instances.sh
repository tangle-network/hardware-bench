#!/usr/bin/env bash
# Inside a toolchain (tools/sandbox-run.sh for the pinned one; tools/sandbox-native.sh for the box's own, development only):
#   1. regenerate the wave-1 DC-DC instances from their seeds and check them against research/wave1-dcdc-instances,
#      whose instance.json and reference design files were checked against board/wave1b's task digests: every file must be
#      byte-identical, and the generator's grade of each reference must equal the pinned image's recorded grade of it
#   2. re-grade every wave-1 agent design here and compare it, value for value, with the grade the board recorded
#      (research/prototype/regrade_wave1.py); also measures what one grade costs, for the search's budget
# usage: <work dir under the repo root> [jobs for the regrade]
set -uo pipefail
cd "$(dirname "$0")/.."
IMAGE=ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3
log() { echo "[instances $(date -u +%H:%M:%S)] $*"; }
# the image's solvers: a Sandbox box puts /nix/profile first, which has another ngspice
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
if [ -f /opt/hwbench/manifest.sha256 ]; then
  [ "$(cat /opt/hwbench/manifest.sha256)" = 715ce9c174d1ce3296f272d22d57af3c0afe6e0f2d446aac3cb360438cf2a34b ] || { log "refusing: this image's package manifest is not the pinned image's"; exit 2; }
  case "$(command -v ngspice)" in /usr/bin/*|/usr/local/bin/*) ;; *) log "refusing: ngspice is not the image's ($(command -v ngspice))"; exit 2 ;; esac
else
  [ "${HWBENCH_DEV:-}" = 1 ] || { log "refusing: not the pinned image; HWBENCH_DEV=1 runs on the box's own tools for development only"; exit 2; }
  log "NOT the pinned toolchain: development only"
fi
W="$1"; JOBS="${2:-2}"
rm -rf "$W"; mkdir -p "$W/build" "$W/tasks" "$W/instances" "$W/regrade"
log "ngspice $(command -v ngspice) $(ngspice -v 2>&1 | grep -m1 -o 'ngspice-[0-9]*') python3 $(python3 -c 'import sys; print(sys.version.split()[0])') HOME=$HOME threads=$HWBENCH_THREADS OMP=${OMP_NUM_THREADS:-unset} manifest=$(cat /opt/hwbench/manifest.sha256 2>/dev/null || echo none)"
log "generate seeds 1-14 (3 at a time)"
seq 1 14 | xargs -P 3 -I{} sh -c "python3 -m hwbench.power.generate --seeds {} --out '$W/build' --work /tmp/hwb-gen-{} > '$W/gen-{}.log' 2>&1; rm -rf /tmp/hwb-gen-{}"
python3 -m hwbench.power.harbor_export --built "$W/build" --out "$W/tasks" --image "$IMAGE" 2>&1 | tail -2
python3 - "$W" <<'EOF'
import json, shutil, sys
from pathlib import Path
sys.path.insert(0, "research/prototype")
from regrade_wave1 import same
w = Path(sys.argv[1])
kept = {t["id"]: t for t in json.loads(Path("research/wave1-dcdc-instances/frozen-tasks.json").read_text())["tasks"]}
files_ok, grades_ok = 0, 0
for iid in sorted(kept):
    mine, kept_dir = w / "tasks" / iid, Path("research/wave1-dcdc-instances") / iid
    pairs = [(mine / "tests/instance.json", kept_dir / "instance.json"),
             (mine / "solution/design/design.json", kept_dir / "reference/design.json"),
             (mine / "solution/design/compensator.cir", kept_dir / "reference/compensator.cir")]
    ok = all(a.is_file() and a.read_bytes() == b.read_bytes() for a, b in pairs)
    files_ok += ok
    g_mine = json.loads((w / "build" / iid / "reference/grade.json").read_text()) if (w / "build" / iid / "reference/grade.json").is_file() else None
    g_kept = json.loads((kept_dir / "reference/grade.json").read_text())
    gok = g_mine is not None and not same(g_kept, g_mine)
    grades_ok += gok
    print(f"instance {iid} files={'same' if ok else 'DIFFERS'} reference_grade_vs_pinned_image={'identical' if gok else 'differs'} frozen_task {kept[iid]['frozen_task_sha256'][:16]}")
    if ok:
        shutil.copy(mine / "tests/instance.json", w / "instances" / f"{iid}.json")
print(f"instances byte-identical {files_ok}/{len(kept)}; reference grades identical to the pinned image's {grades_ok}/{len(kept)}")
EOF
log "regrade the 100 wave-1 agent designs ($JOBS at a time)"
python3 research/prototype/regrade_wave1.py --instances "$W/instances" --designs research/wave1-dcdc-designs \
  --out "$W/regrade" --jobs "$JOBS" --log "$W/regrade.log" 2>&1 | grep -E '^regrade' | cut -c1-330
rc=${PIPESTATUS[0]}
log "regrade exit $rc"
exit $rc
