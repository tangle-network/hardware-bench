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
if [ -z "${HWBENCH_EXTRA_CA:-}" ] && [ ! -s /etc/ssl/certs/ca-certificates.crt ]; then
  # Stock ubuntu:24.04 has no CA bundle, and the snapshot service is https only: bootstrap the bundle from the
  # plain archive first (apt verifies the signed index), then pin everything else to the snapshot.
  apt-get update
  apt-get install -y --no-install-recommends ca-certificates
fi
apt-get update --snapshot "${APT_SNAPSHOT}"
apt-get install -y --no-install-recommends --snapshot "${APT_SNAPSHOT}" \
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
