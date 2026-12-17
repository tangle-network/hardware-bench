#!/usr/bin/env bash
# Development only, on the Sandbox box's own ngspice (tools/sandbox-native.sh v2-work/native tools/prototype-pilot.sh
# <instance> <pop> <generations>): the frozen instances and the agent re-grade (tools/prototype-instances.sh), then a
# short run of the search on one instance for timing, the stage split and bugs. Not the pinned toolchain: no result.
set -uo pipefail
cd "$(dirname "$0")/.."
ID="${1:-dcdc-001}"; POP="${2:-20}"; GEN="${3:-3}"
bash tools/prototype-instances.sh v2-work/native 2 || echo "instances step exit $?"
python3 research/prototype/search.py --instance "v2-work/native/instances/$ID.json" --reference "v2-work/native/build/$ID/reference" \
  --out "v2-work/native/search-$ID" --pop "$POP" --generations "$GEN" --workers "$(nproc)" --seed 1 2>&1 | grep -v '^HWB-CHUNK' | cut -c1-1500
