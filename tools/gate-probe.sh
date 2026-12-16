#!/usr/bin/env bash
# One-off probe: nix on the sandbox host and nixpkgs solver attributes.
set -uo pipefail
date -u
echo "NIX_CLI_LAYER_PATH=${NIX_CLI_LAYER_PATH:-}"; ls /nix/clis/bin 2>/dev/null | head -40
NIX="$(PATH="$NIX_BIN_PATH:$PATH" command -v nix || true)"
[ -n "$NIX" ] || NIX="$(ls -d /nix/store/*-nix-2*/bin/nix 2>/dev/null | head -1)"
echo "NIX=$NIX"; which ngspice gmsh ElmerSolver openEMS python3 micromamba conda pip 2>&1
python3 -c 'import numpy, scipy; print("numpy", numpy.__version__, "scipy", scipy.__version__)' 2>&1
[ -n "$NIX" ] || exit 5
"$NIX" --version
export NIX_CONFIG="experimental-features = nix-command flakes"
REV=nixos-25.11
for a in ngspice openems csxcad gmsh elmerfem calculix-ccx python3Packages.python-openems python3Packages.openems python3Packages.csxcad python3Packages.gmsh; do
  printf '%s: ' "$a"; timeout 300 "$NIX" eval --raw "github:NixOS/nixpkgs/$REV#$a.version" 2>&1 | tail -1; echo
done
"$NIX" flake metadata "github:NixOS/nixpkgs/$REV" 2>&1 | grep -E 'Revision|Last modified'
echo "== realise solvers"
time timeout 900 "$NIX" shell "github:NixOS/nixpkgs/$REV#ngspice" "github:NixOS/nixpkgs/$REV#elmerfem" "github:NixOS/nixpkgs/$REV#gmsh" "github:NixOS/nixpkgs/$REV#openems" -c bash -c 'ngspice --version | head -2; which ElmerSolver ElmerGrid gmsh openEMS' 2>&1 | tail -8
