#!/usr/bin/env bash
# Build the toolchain image and print its versions; run inside a beelink-gate / Tangle Sandbox.
set -euo pipefail
cd "$(dirname "$0")/.."
date -u
docker build --progress=plain -t hwbench-toolchain:dev images/toolchain 2>&1 | tail -80
docker run --rm hwbench-toolchain:dev cat /opt/hwbench/toolchain-versions.txt
docker image inspect hwbench-toolchain:dev --format 'image id {{.Id}} size {{.Size}}'
date -u
