#!/usr/bin/env bash
# One-off probe of what a sandbox gate offers: network path, proxy, OS, package managers.
set -uo pipefail
date -u; nproc; free -g | head -2; df -h . | tail -1
cat /etc/os-release | head -3
echo "== env names"; bash -c 'compgen -e' | grep -iE 'proxy|nix|docker' 
echo "== /nix/profile/bin"; ls /nix/profile/bin | head -80
echo "== host egress"
for u in https://pypi.org/simple/ http://archive.ubuntu.com/ubuntu/ https://snapshot.ubuntu.com/ https://ppa.launchpadcontent.net/ https://conda.anaconda.org/conda-forge/ https://cache.nixos.org/ https://github.com/; do
  printf '%s -> ' "$u"; timeout 20 curl -sS -o /dev/null -w '%{http_code}\n' "$u" 2>&1 | tail -1
done
cat /etc/resolv.conf
echo "== container with host proxy env and network=host"
timeout 120 docker run --rm --network host ubuntu:24.04 bash -c 'apt-get update 2>&1 | tail -2' 2>&1 | tail -3
timeout 120 docker run --rm -e http_proxy -e https_proxy -e HTTP_PROXY -e HTTPS_PROXY ubuntu:24.04 bash -c 'apt-get update 2>&1 | tail -2' 2>&1 | tail -3
