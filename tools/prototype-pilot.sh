#!/usr/bin/env bash
# Development only, on the Sandbox box's own ngspice (tools/sandbox-native.sh v2-work tools/prototype-pilot.sh <instance>
# <pop> <generations>): a short run of tools/prototype-search.sh for bugs and timing. Not the pinned toolchain: no result.
set -uo pipefail
cd "$(dirname "$0")/.."
HWBENCH_DEV=1 bash tools/prototype-search.sh "${1:-dcdc-001}" --pop "${2:-30}" --generations "${3:-4}" --workers "$(nproc)" 2>&1 | grep -v '^HWB-CHUNK' | cut -c1-1800
