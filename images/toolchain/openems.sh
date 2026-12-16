#!/usr/bin/env bash
# openEMS (FDTD) with CSXCAD and their Python bindings, built from a pinned openEMS-Project commit into /usr/local.
# Not packaged for Ubuntu 24.04 (Debian ships only the 2019 Octave build). Build deps come from the same apt snapshot
# install.sh pinned the sources to. Runs after install.sh.
set -euo pipefail
OPENEMS_PROJECT_SHA="${OPENEMS_PROJECT_SHA:-6290cef69450b7624499362012de4c22c0ebb471}"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  git cmake build-essential cython3 python3-dev python3-setuptools python3-pip python3-numpy python3-h5py \
  libhdf5-dev libvtk9-dev libcgal-dev libtinyxml-dev libexpat1-dev \
  libboost-thread-dev libboost-system-dev libboost-date-time-dev libboost-serialization-dev libboost-chrono-dev \
  libboost-program-options-dev
rm -rf /var/lib/apt/lists/*
src=/tmp/openEMS-Project
git clone https://github.com/thliebig/openEMS-Project.git "$src"
git -C "$src" checkout -q "$OPENEMS_PROJECT_SHA"
git -C "$src" submodule update --init --recursive
cmake -S "$src" -B /tmp/openEMS-build -DCMAKE_INSTALL_PREFIX=/usr/local -DBUILD_APPCSXCAD=NO -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/openEMS-build -j"$(nproc)"
ldconfig
export CSXCAD_INSTALL_PATH=/usr/local OPENEMS_INSTALL_PATH=/usr/local
pip3 install --break-system-packages --no-build-isolation --no-deps "$src/CSXCAD/python"
pip3 install --break-system-packages --no-build-isolation --no-deps "$src/openEMS/python"
mkdir -p /opt/hwbench
{ echo "openEMS-Project ${OPENEMS_PROJECT_SHA}"; git -C "$src" submodule status --recursive; } > /opt/hwbench/openems-version.txt
rm -rf "$src" /tmp/openEMS-build
python3 -c 'import openEMS, CSXCAD; print("openEMS python ok")'
