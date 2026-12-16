#!/usr/bin/env bash
# Thermal dev loop on a sandbox gate (no docker there): realise gmsh + Elmer + numpy/scipy from the pinned
# nixpkgs of nix/toolchain.nix, run the thermal generator for the given seeds, export build/ between markers.
# The proof of record stays tools/gate-proof.sh in the docker toolchain image.
# usage: tools/gate-thermal-dev.sh <seeds>
set -uo pipefail
cd "$(dirname "$0")/.."
date -u; nproc
export PATH="${NIX_BIN_PATH:-}:$PATH"
if ! command -v nix >/dev/null; then
  NIXBIN="$(ls -d /nix/store/*-nix-2*/bin 2>/dev/null | grep -v -- '-man\|-dev\|-doc' | tail -1)"
  export PATH="$NIXBIN:$PATH"
fi
export NIX_CONFIG="experimental-features = nix-command flakes
sandbox = false"
REV="$(grep -o 'rev = "[0-9a-f]*"' nix/toolchain.nix | cut -d'"' -f2)"
t0=$(date +%s)
TC="$(nix build --impure --no-link --print-out-paths --expr "
let pkgs = import (builtins.fetchTarball \"https://github.com/NixOS/nixpkgs/archive/$REV.tar.gz\") { };
in pkgs.buildEnv { name = \"hwbench-thermal-dev\"; paths = [ pkgs.gmsh pkgs.elmerfem
  (pkgs.python3.withPackages (p: [ p.numpy p.scipy p.gmsh ])) pkgs.coreutils pkgs.gnugrep ]; }" 2>/tmp/nix-build.log)" \
  || { tail -40 /tmp/nix-build.log; exit 4; }
echo "toolchain $TC ($(( $(date +%s) - t0 ))s)"
export PATH="$TC/bin:$PATH" HWBENCH_THREADS="$(nproc)" OMP_NUM_THREADS=4 PYTHONPATH="$PWD"
gmsh --version 2>&1 | head -1; ElmerSolver 2>&1 | grep -i version | head -2
rm -rf build; mkdir -p build
python3 -m hwbench.thermal.generate --seeds "$1" --out build/thermal --work build/twork > build/gen.log 2>&1; rc=$?
tail -60 build/gen.log
find build/twork -name '*.vtu' -delete
echo "=====HWB-EXPORT-BEGIN build"
tar -czf - build | base64 -w 0; echo
echo "=====HWB-EXPORT-END"
exit $rc
