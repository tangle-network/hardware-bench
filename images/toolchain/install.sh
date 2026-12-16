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
  cmake cython3 python3-dev python3-setuptools libhdf5-dev libvtk9-dev libcgal-dev libtinyxml-dev libexpat1-dev \
  libboost-thread-dev libboost-system-dev libboost-date-time-dev libboost-serialization-dev libboost-chrono-dev \
  libboost-program-options-dev \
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
# openEMS (FDTD) with CSXCAD and their Python bindings: not packaged for Ubuntu 24.04 (Debian ships only the 2019
# Octave build), so build the pinned openEMS-Project commit from source into /usr/local.
OPENEMS_PROJECT_SHA=6290cef69450b7624499362012de4c22c0ebb471
git clone --recurse-submodules https://github.com/thliebig/openEMS-Project.git /tmp/openEMS-Project
git -C /tmp/openEMS-Project checkout "${OPENEMS_PROJECT_SHA}"
git -C /tmp/openEMS-Project submodule update --init --recursive
cmake -S /tmp/openEMS-Project -B /tmp/openEMS-build -DCMAKE_INSTALL_PREFIX=/usr/local -DBUILD_APPCSXCAD=NO -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/openEMS-build -j"$(nproc)"
cmake --install /tmp/openEMS-build || true  # the superbuild installs each subproject during the build
ldconfig
export CSXCAD_INSTALL_PATH=/usr/local OPENEMS_INSTALL_PATH=/usr/local
pip3 install --break-system-packages --no-build-isolation --no-deps /tmp/openEMS-Project/CSXCAD/python
pip3 install --break-system-packages --no-build-isolation --no-deps /tmp/openEMS-Project/openEMS/python
echo "openEMS-Project ${OPENEMS_PROJECT_SHA} $(git -C /tmp/openEMS-Project submodule status | tr '\n' ' ')" > /opt/openems-version.txt
rm -rf /tmp/openEMS-Project /tmp/openEMS-build
printf 'set ngbehavior=ltpsa\nset num_threads=4\n' > /etc/skel/.spiceinit
cp /etc/skel/.spiceinit /root/.spiceinit
