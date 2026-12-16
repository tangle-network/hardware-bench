#!/usr/bin/env bash
# Dev loop on a sandbox gate: install the pinned toolchain into stock ubuntu:24.04 and run a command in it.
# usage: tools/gate-dev.sh <command...>   (runs from the repo root inside the container at /w)
set -euo pipefail
cd "$(dirname "$0")/.."
date -u; id; which docker || { echo "no docker"; exit 3; }
docker pull -q "${HWBENCH_BASE:-ubuntu:24.04}" && docker image inspect "${HWBENCH_BASE:-ubuntu:24.04}" --format "base {{index .RepoDigests 0}}"
docker run --rm -e HWBENCH_THREADS="$(nproc)" -v "$PWD":/w -w /w "${HWBENCH_BASE:-ubuntu:24.04}" bash -c \
  "images/toolchain/install.sh > /tmp/install.log 2>&1 || { tail -50 /tmp/install.log; exit 4; }; $*" 2>&1
