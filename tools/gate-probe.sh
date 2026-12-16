#!/usr/bin/env bash
# One-off probe: nix on the sandbox host and nixpkgs solver attributes.
set -uo pipefail
date -u
echo "NIX_BIN_PATH=$NIX_BIN_PATH"; ls "$NIX_BIN_PATH" | head; ls "${NIX_CLI_LAYER_PATH:-/nonexistent}" 2>/dev/null | head -3
NIX="$NIX_BIN_PATH/nix"; [ -x "$NIX" ] || NIX="$(ls -d "$NIX_BIN_PATH"/bin/nix 2>/dev/null)"
"$NIX" --version
export NIX_CONFIG="experimental-features = nix-command flakes"
REV=nixos-25.11
for a in ngspice openems csxcad gmsh elmerfem calculix-ccx python3Packages.python-openems python3Packages.openems python3Packages.csxcad python3Packages.gmsh; do
  printf '%s: ' "$a"; timeout 300 "$NIX" eval --raw "github:NixOS/nixpkgs/$REV#$a.version" 2>&1 | tail -1; echo
done
"$NIX" flake metadata "github:NixOS/nixpkgs/$REV" 2>&1 | grep -E 'Revision|Last modified'
echo "== realise solvers"
time timeout 900 "$NIX" shell "github:NixOS/nixpkgs/$REV#ngspice" "github:NixOS/nixpkgs/$REV#elmerfem" "github:NixOS/nixpkgs/$REV#gmsh" "github:NixOS/nixpkgs/$REV#openems" -c bash -c 'ngspice --version | head -2; which ElmerSolver ElmerGrid gmsh openEMS' 2>&1 | tail -8
