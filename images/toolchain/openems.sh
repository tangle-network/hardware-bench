#!/usr/bin/env bash
# openEMS (FDTD) with CSXCAD and their Python bindings, built from a pinned openEMS-Project commit into /usr/local.
# Not packaged for Ubuntu 24.04 (Debian ships only the 2019 Octave build). Build deps come from the same apt snapshot
# install.sh pinned the sources to. Runs after install.sh.
set -euo pipefail
OPENEMS_PROJECT_SHA="${OPENEMS_PROJECT_SHA:-6290cef69450b7624499362012de4c22c0ebb471}"
export DEBIAN_FRONTEND=noninteractive
APT_SNAPSHOT="${APT_SNAPSHOT:-20261216T050000Z}"
PKGS=(
  git cmake build-essential cython3 python3-dev python3-setuptools python3-pip python3-numpy python3-h5py
  libhdf5-dev libvtk9-dev libcgal-dev libtinyxml-dev libexpat1-dev
  libboost-thread-dev libboost-system-dev libboost-date-time-dev libboost-serialization-dev libboost-chrono-dev
  libboost-program-options-dev
)
apt-get update
# Same pinning as install.sh: the snapshot index fixes every version and sha256; the .debs come from the archive pool in
# parallel (the snapshot serves them ~13x slower), falling back to the snapshot, and apt verifies each one.
dir=/var/cache/apt/archives
apt-get install -y --no-install-recommends --print-uris "${PKGS[@]}" | grep -E "^'https?://" \
  | while read -r url file _size _sum; do url="${url//\'/}"; echo "${url#*snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/} $url $file"; done \
  | xargs -P 8 -n 3 sh -c 'curl -fsSL --retry 3 -o "'"$dir"'/$2.part" "http://archive.ubuntu.com/ubuntu/$0" \
      || curl -fsSL --retry 3 -o "'"$dir"'/$2.part" "$1"; mv "'"$dir"'/$2.part" "'"$dir"'/$2"' \
  || echo "parallel fetch incomplete; apt downloads the rest from the snapshot"
apt-get install -y --no-install-recommends "${PKGS[@]}"
# this layer's packages, same format as /opt/hwbench/manifest.tsv (kept separate: the Sandbox snapshot has no openEMS)
mkdir -p /opt/hwbench
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' | sort | while IFS=$'\t' read -r pkg ver arch; do
  sha=$(apt-cache show "${pkg}:${arch}=${ver}" 2>/dev/null | awk '/^SHA256:/{print $2; exit}')
  printf '%s\t%s\t%s\t%s\n' "$pkg" "$ver" "$arch" "${sha:-unknown}"
done | comm -13 /opt/hwbench/manifest.tsv - > /opt/hwbench/openems-manifest.tsv || true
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
