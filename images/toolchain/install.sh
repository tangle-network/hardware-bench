#!/usr/bin/env bash
# Single source of truth for the toolchain. Used by the Dockerfile and by dev runs in stock ubuntu:24.04.
set -euo pipefail
APT_SNAPSHOT="${APT_SNAPSHOT:-20261201T000000Z}"
export DEBIAN_FRONTEND=noninteractive
# Behind a TLS-intercepting egress proxy (Tangle Sandbox dev runs), trust its CA for apt.
if [ -n "${HWBENCH_EXTRA_CA:-}" ] && [ -f "${HWBENCH_EXTRA_CA}" ]; then
  echo "Acquire::https::CaInfo \"${HWBENCH_EXTRA_CA}\";" > /etc/apt/apt.conf.d/99hwbench-ca
  [ -n "${https_proxy:-}" ] && echo "Acquire::https::Proxy \"${https_proxy}\";" >> /etc/apt/apt.conf.d/99hwbench-ca
  [ -n "${http_proxy:-}" ] && echo "Acquire::http::Proxy \"${http_proxy}\";" >> /etc/apt/apt.conf.d/99hwbench-ca
  sed -i 's#http://#https://#g' /etc/apt/sources.list.d/ubuntu.sources
fi
SNAP=(--snapshot "${APT_SNAPSHOT}")
if [ -z "${HWBENCH_EXTRA_CA:-}" ]; then
  # Stock ubuntu:24.04 has no CA bundle yet, and apt's --snapshot always fetches over https. Point the sources at
  # the snapshot over http instead; apt still verifies the signed index against the Ubuntu archive keyring.
  sed -i -E "s#^URIs: http://(archive|security|ports)\.ubuntu\.com/ubuntu/?#URIs: http://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/#" \
    /etc/apt/sources.list.d/ubuntu.sources
  grep '^URIs:' /etc/apt/sources.list.d/ubuntu.sources
  SNAP=()
fi
apt-get update "${SNAP[@]}"
apt-get install -y --no-install-recommends "${SNAP[@]}" \
  ca-certificates curl git jq less nano procps time unzip xz-utils zstd gnupg software-properties-common \
  build-essential \
  python3 python3-pip python3-venv python3-numpy python3-scipy python3-h5py python3-matplotlib \
  ngspice \
  openems python3-openems python3-csxcad \
  gmsh python3-gmsh \
  calculix-ccx
# Elmer FEM from the CSC Elmer PPA (not in the Ubuntu archive).
if [ -n "${HWBENCH_EXTRA_CA:-}" ]; then
  cp "${HWBENCH_EXTRA_CA}" /usr/local/share/ca-certificates/hwbench-egress.crt && update-ca-certificates >/dev/null
fi
add-apt-repository -y ppa:elmer-csc-ubuntu/elmer-csc-ppa
apt-get update
apt-get install -y --no-install-recommends elmerfem-csc
rm -rf /var/lib/apt/lists/*
printf 'set ngbehavior=ltpsa\nset num_threads=4\n' > /etc/skel/.spiceinit
cp /etc/skel/.spiceinit /root/.spiceinit
