#!/usr/bin/env bash
# One-off probe of what a sandbox gate offers: container DNS, nix and nixpkgs solver availability.
set -uo pipefail
date -u; nproc; free -g | head -2; df -h . | tail -1
echo "== docker --dns"
timeout 120 docker run --rm --dns 1.1.1.1 ubuntu:24.04 bash -c 'getent hosts archive.ubuntu.com || cat /etc/resolv.conf' 2>&1 | tail -3
echo "== docker default resolv"
timeout 60 docker run --rm ubuntu:24.04 cat /etc/resolv.conf 2>&1 | tail -3
echo "== nix"
nix --version; cat /etc/nix/nix.conf 2>/dev/null | head; echo NIX_PATH=${NIX_PATH:-}
for p in ngspice openems csxcad gmsh elmerfem calculix-ccx; do
  printf '%s: ' "$p"; timeout 300 nix --extra-experimental-features 'nix-command flakes' eval --raw "nixpkgs#${p}.version" 2>&1 | tail -1; echo
done
timeout 300 nix --extra-experimental-features 'nix-command flakes' eval --raw 'nixpkgs#python3Packages.python-openems.version' 2>&1 | tail -1; echo
timeout 300 nix --extra-experimental-features 'nix-command flakes' flake metadata nixpkgs 2>&1 | grep -E 'Locked URL|Revision' | head -3
echo "== nix shell ngspice"
time timeout 600 nix --extra-experimental-features 'nix-command flakes' shell nixpkgs#ngspice -c ngspice --version 2>&1 | tail -3
