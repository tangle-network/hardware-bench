#!/usr/bin/env bash
# Dev loop on a sandbox gate: realise the pinned nix toolchain, then run a command with it on PATH.
# usage: tools/gate-nix.sh <command...>
set -euo pipefail
cd "$(dirname "$0")/.."
date -u
export PATH="${NIX_BIN_PATH:-}:$PATH"
if ! command -v nix >/dev/null; then
  NIXBIN="$(ls -d /nix/store/*-nix-2*/bin 2>/dev/null | grep -v -- '-man\|-dev\|-doc' | tail -1)"
  [ -n "$NIXBIN" ] || { echo "no nix on this runner"; exit 3; }
  export PATH="$NIXBIN:$PATH"
fi
nix --version
export NIX_CONFIG="experimental-features = nix-command flakes
sandbox = false"
t0=$(date +%s)
TC="$(nix build --impure --no-link --print-out-paths -f nix/toolchain.nix 2>/tmp/nix-build.log)" || { tail -40 /tmp/nix-build.log; exit 4; }
echo "toolchain $TC ($(( $(date +%s) - t0 ))s)"
export PATH="$TC/bin:$PATH" HWBENCH_THREADS="$(nproc)" OMP_NUM_THREADS=4
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
"$@"
