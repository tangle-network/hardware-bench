#!/usr/bin/env bash
# One NSGA-II search over the wave-1 DC-DC design space for one frozen instance, inside the pinned toolchain, in a box
# made from the pinned image (a lane with the tangle CLI runs tools/hwb-runs.sh, which runs this).
#   1. refuse unless the box is the pinned image: /opt/hwbench/manifest.sha256 equals the pinned image's, and ngspice is
#      the image's (/usr/bin; a Sandbox box puts /nix/profile first, which has another ngspice)
#   2. research/prototype/search.py on research/wave1-dcdc-instances/<id> (instance.json and the generator's reference
#      design, each checked against board/wave1b's task digest), output under v2-work/search/<id>
#   3. print that directory as a base64 tar.gz between HWB-EXPORT markers; the per-generation HWB-CHUNK lines in the
#      log carry the same records as they are produced, so a box that goes away loses nothing printed
# usage: tools/prototype-search.sh <instance id> [search.py options...]; HWBENCH_DEV=1 allows the box's own tools (development only)
set -uo pipefail
cd "$(dirname "$0")/.."
ID="$1"; shift
PIN=715ce9c174d1ce3296f272d22d57af3c0afe6e0f2d446aac3cb360438cf2a34b
I="research/wave1-dcdc-instances/$ID"
log() { echo "[search-run $(date -u +%H:%M:%S)] $*"; }
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
if [ -f /opt/hwbench/manifest.sha256 ]; then
  export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
  [ "$(cat /opt/hwbench/manifest.sha256)" = "$PIN" ] || { log "refusing: this image's package manifest is not the pinned image's ($(cat /opt/hwbench/manifest.sha256))"; exit 2; }
  case "$(command -v ngspice)" in /usr/bin/*|/usr/local/bin/*) ;; *) log "refusing: ngspice is not the image's ($(command -v ngspice))"; exit 2 ;; esac
else
  [ "${HWBENCH_DEV:-}" = 1 ] || { log "refusing: not the pinned image (no /opt/hwbench/manifest.sha256); HWBENCH_DEV=1 runs on the box's own tools for development only"; exit 2; }
  log "NOT the pinned toolchain: development only"
fi
SEED=$(python3 -c 'import json,sys; print(next(t["seed"] for t in json.load(open(sys.argv[1]))["tasks"] if t["id"] == sys.argv[2]))' research/wave1-dcdc-instances/frozen-tasks.json "$ID") || exit 2
log "box: id=$(id -un) nproc=$(nproc) mem=$(free -m | awk 'NR==2{print $2}')M ngspice=$(command -v ngspice) $(ngspice -v 2>&1 | grep -m1 -o 'ngspice-[0-9]*') OMP_NUM_THREADS=${OMP_NUM_THREADS:-unset} HOME=$HOME instance=$ID seed=$SEED args=$*"
python3 research/prototype/search.py --instance "$I/instance.json" --reference "$I/reference" --out "v2-work/search/$ID" --seed "$SEED" "$@"
rc=$?
log "search exit $rc"
if [ -d "v2-work/search/$ID" ]; then
  echo "=====HWB-EXPORT-BEGIN v2-work/search/$ID"
  tar -czf - "v2-work/search/$ID" | base64 -w 0; echo
  echo "=====HWB-EXPORT-END"
fi
exit $rc
