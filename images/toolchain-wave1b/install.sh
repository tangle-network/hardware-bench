#!/usr/bin/env bash
# Single source of truth for the toolchain. Used by the Dockerfile and by dev runs in stock ubuntu:24.04.
set -euo pipefail
APT_SNAPSHOT="${APT_SNAPSHOT:-20261216T050000Z}"
export DEBIAN_FRONTEND=noninteractive
# Behind a TLS-intercepting egress proxy (Tangle Sandbox dev runs), trust its CA for apt.
if [ -n "${HWBENCH_EXTRA_CA:-}" ] && [ -f "${HWBENCH_EXTRA_CA}" ]; then
  echo "Acquire::https::CaInfo \"${HWBENCH_EXTRA_CA}\";" > /etc/apt/apt.conf.d/99hwbench-ca
  [ -n "${https_proxy:-}" ] && echo "Acquire::https::Proxy \"${https_proxy}\";" >> /etc/apt/apt.conf.d/99hwbench-ca
  [ -n "${http_proxy:-}" ] && echo "Acquire::http::Proxy \"${http_proxy}\";" >> /etc/apt/apt.conf.d/99hwbench-ca
  sed -i 's#http://#https://#g' /etc/apt/sources.list.d/ubuntu.sources
fi
# snapshot.ubuntu.com serves only https, and stock ubuntu:24.04 has no CA bundle: bootstrap ca-certificates from the
# base image's own archive (its version is recorded in the manifest below), then pin the archive to the snapshot.
if [ -z "${HWBENCH_EXTRA_CA:-}" ]; then
  apt-get update
  apt-get install -y --no-install-recommends ca-certificates curl
fi
sed -i -E "s#https?://(archive|security)\.ubuntu\.com/ubuntu/?#https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/#g" \
  /etc/apt/sources.list.d/ubuntu.sources
grep -q "snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}" /etc/apt/sources.list.d/ubuntu.sources
rm -rf /var/lib/apt/lists/*
echo 'Acquire::Retries "6";' > /etc/apt/apt.conf.d/80hwbench-retries
apt-get update
PKGS=(
  ca-certificates curl git jq less nano procps time unzip xz-utils zstd gnupg software-properties-common
  build-essential
  python3 python3-pip python3-venv python3-numpy python3-scipy python3-h5py python3-matplotlib
  ngspice
  gmsh python3-gmsh
  calculix-ccx
)
# snapshot.ubuntu.com serves .debs about 13x slower than the archive. The snapshot index still decides every version and
# sha256; the .debs are fetched in parallel from the archive pool (same paths), falling back to the snapshot on a miss,
# and apt verifies each file against the snapshot index before installing.
fetch_debs() {  # <packages...>; a .deb not under the snapshot URL (the Elmer PPA) keeps its own URL
  local dir=/var/cache/apt/archives
  apt-get install -y --no-install-recommends --print-uris "$@" | grep -E "^'https?://" \
    | while read -r url file _size _sum; do
        url="${url//\'/}"
        echo "${url#*snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/} $url $file"
      done \
    | xargs -P 8 -n 3 sh -c 'curl -fsSL --retry 3 -o "'"$dir"'/$2.part" "http://archive.ubuntu.com/ubuntu/$0" \
        || curl -fsSL --retry 3 -o "'"$dir"'/$2.part" "$1"; mv "'"$dir"'/$2.part" "'"$dir"'/$2"'
}
command -v curl > /dev/null && fetch_debs "${PKGS[@]}" || echo "fetch_debs skipped; apt downloads from the snapshot"
apt-get install -y --no-install-recommends "${PKGS[@]}"
# Elmer FEM from the CSC Elmer PPA (not in the Ubuntu archive).
if [ -n "${HWBENCH_EXTRA_CA:-}" ]; then
  cp "${HWBENCH_EXTRA_CA}" /usr/local/share/ca-certificates/hwbench-egress.crt && update-ca-certificates >/dev/null
fi
add-apt-repository -y ppa:elmer-csc-ubuntu/elmer-csc-ppa
echo 'Acquire::Retries "6";' > /etc/apt/apt.conf.d/80hwbench-retries
apt-get update
command -v curl > /dev/null && fetch_debs elmerfem-csc || echo "fetch_debs skipped for Elmer"
apt-get install -y --no-install-recommends elmerfem-csc
# Package manifest: one line per installed package, "package<TAB>version<TAB>arch<TAB>sha256 of its .deb", sorted.
# The Docker image and the Tangle Sandbox snapshot built from this same script must emit identical manifests.
mkdir -p /opt/hwbench
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' | sort | while IFS=$'\t' read -r pkg ver arch; do
  sha=$(apt-cache show "${pkg}:${arch}=${ver}" 2>/dev/null | awk '/^SHA256:/{print $2; exit}')
  printf '%s\t%s\t%s\t%s\n' "$pkg" "$ver" "$arch" "${sha:-unknown}"
done > /opt/hwbench/manifest.tsv
sha256sum /opt/hwbench/manifest.tsv | cut -d' ' -f1 > /opt/hwbench/manifest.sha256
rm -rf /var/lib/apt/lists/*
printf 'set ngbehavior=ltpsa\nset num_threads=4\n' > /etc/skel/.spiceinit
cp /etc/skel/.spiceinit /root/.spiceinit
