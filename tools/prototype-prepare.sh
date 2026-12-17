#!/usr/bin/env bash
# Inside the pinned toolchain (tools/sandbox-run.sh v2-work/prepare tools/prototype-prepare.sh): regenerate the frozen
# wave-1 DC-DC instances and check them against board/wave1b's task digests, then re-grade the 100 wave-1 agent designs
# and compare each with the grade the board recorded (tools/prototype-instances.sh). Nothing here is a search.
set -uo pipefail
cd "$(dirname "$0")/.."
bash tools/prototype-instances.sh v2-work/prepare 2
