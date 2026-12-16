#!/usr/bin/env bash
# Dev loop on a sandbox gate host (Debian trixie runner with ngspice/gmsh in its nix profile).
# usage: tools/gate-host.sh <export-dir> <command...>
# Runs the command from the repo root, then prints <export-dir> as a base64 tar.gz between markers
# so the launcher log carries the generated artifacts back.
set -uo pipefail
cd "$(dirname "$0")/.."
date -u; nproc; ngspice --version 2>&1 | grep -i 'ngspice-' | head -1
export PYTHONPATH="$PWD" HWBENCH_THREADS="$(nproc)"
EXPORT="$1"; shift
"$@"; rc=$?
if [ -d "$EXPORT" ]; then
  echo "=====HWB-EXPORT-BEGIN $EXPORT"
  tar -czf - -C "$(dirname "$EXPORT")" "$(basename "$EXPORT")" | base64 -w 0; echo
  echo "=====HWB-EXPORT-END"
fi
date -u
exit $rc
