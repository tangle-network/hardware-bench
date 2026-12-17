#!/usr/bin/env bash
# One job inside the pinned toolchain, in a Tangle Sandbox run (beelink-gate, BEELINK_GATE_SANDBOX=only):
#   1. build and prove the toolchain image (tools/sandbox-image.sh; refuses a package manifest that is not the pinned one)
#   2. run <command...> from the repo root inside it, as the checker box runs the grader: root, HOME=/root, the repo at
#      /w on PYTHONPATH, /usr/bin first on PATH (the Sandbox's /nix/profile is not in the container, but the grader
#      scripts set it anyway), HWBENCH_THREADS = the box's CPUs
#   3. print <export dir> (under the repo root) as a base64 tar.gz between HWB-EXPORT markers, if it exists
# The run's stdout carries everything, so a job that prints its results as it goes loses nothing if the box goes away.
# usage: tools/sandbox-run.sh <export dir under the repo root> <command...>
set -uo pipefail
cd "$(dirname "$0")/.."
EXPORT="$1"; shift
log() { echo "[sandbox-run $(date -u +%H:%M:%S)] $*"; }
log "box: $(id -un) nproc=$(nproc) mem=$(free -m | awk 'NR==2{print $2}')M disk=$(df -h --output=avail /tmp | tail -1 | tr -d ' ') tools: ngspice=$(command -v ngspice) docker=$(command -v docker)"
OUT=$(mktemp /tmp/hwb-image-XXXXXX)
t0=$(date +%s)
bash tools/sandbox-image.sh > "$OUT" 2>&1; rc=$?
cat "$OUT"
IMG=$(grep '^IMAGE=' "$OUT" | tail -1 | cut -d= -f2)
rm -f "$OUT"
if [ $rc != 0 ] || [ -z "$IMG" ]; then log "toolchain image not proven (exit $rc)"; exit "${rc//0/3}"; fi
log "toolchain $IMG proven in $(( $(date +%s) - t0 ))s; running: $*"
export HWBENCH_THREADS="$(nproc)"
docker run --rm --network none -e HOME=/root -e HWBENCH_THREADS -e PYTHONPATH=/w \
  -e PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" -v "$PWD":/w -w /w "$IMG" "$@"
rc=$?
log "command exit $rc after $(( $(date +%s) - t0 ))s"
if [ -d "$EXPORT" ]; then
  echo "=====HWB-EXPORT-BEGIN $EXPORT"
  tar -czf - "$EXPORT" | base64 -w 0; echo
  echo "=====HWB-EXPORT-END"
fi
exit $rc
