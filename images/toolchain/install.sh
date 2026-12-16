#!/usr/bin/env bash
# Single source of truth for the toolchain. Used by the Dockerfile and by dev runs in stock ubuntu:24.04.
set -euo pipefail
APT_SNAPSHOT="${APT_SNAPSHOT:-20261201T000000Z}"
export DEBIAN_FRONTEND=noninteractive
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
add-apt-repository -y ppa:elmer-csc-ubuntu/elmer-csc-ppa
apt-get update
apt-get install -y --no-install-recommends elmerfem-csc
rm -rf /var/lib/apt/lists/*
printf 'set ngbehavior=ltpsa\nset num_threads=4\n' > /etc/skel/.spiceinit
cp /etc/skel/.spiceinit /root/.spiceinit
