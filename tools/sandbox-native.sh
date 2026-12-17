#!/usr/bin/env bash
# One job on the Sandbox box's own tools, in a Tangle Sandbox run (beelink-gate, BEELINK_GATE_SANDBOX=only), for
# development only: the box's ngspice (/nix/profile, 45) is not the pinned image's (42), so nothing decided here is a
# result. tools/sandbox-run.sh is the pinned route. Runs <command...> from the repo root with the repo on PYTHONPATH and
# HWBENCH_THREADS = the box's CPUs, then prints <export dir> (under the repo root) as a base64 tar.gz between markers.
# usage: tools/sandbox-native.sh <export dir under the repo root> <command...>
set -uo pipefail
cd "$(dirname "$0")/.."
EXPORT="$1"; shift
log() { echo "[native $(date -u +%H:%M:%S)] $*"; }
log "box: $(id -un) nproc=$(nproc) mem=$(free -m | awk 'NR==2{print $2}')M python3=$(command -v python3) ($(python3 -c 'import sys; print(sys.version.split()[0])')) ngspice=$(command -v ngspice) $(ngspice -v 2>&1 | grep -m1 -o 'ngspice-[0-9]*') numpy=$(python3 -c 'import numpy; print(numpy.__version__)') HOME=$HOME (NOT the pinned toolchain: development only)"
export HWBENCH_THREADS="$(nproc)" PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
t0=$(date +%s)
"$@"
rc=$?
log "command exit $rc after $(( $(date +%s) - t0 ))s"
if [ -d "$EXPORT" ]; then
  echo "=====HWB-EXPORT-BEGIN $EXPORT"
  tar -czf - "$EXPORT" | base64 -w 0; echo
  echo "=====HWB-EXPORT-END"
fi
exit $rc
