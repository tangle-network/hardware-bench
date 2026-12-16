#!/usr/bin/env bash
# Install the solver toolchain without root, for a Tangle Sandbox box (Ubuntu 24.04, uid 1000, no sudo).
# apt resolves against the box's own dpkg status, so only what the box lacks is downloaded; each .deb is unpacked
# into <prefix>/root and <prefix>/env.sh points PATH, libraries and Python at it.
# Packages come from archive.ubuntu.com (signed by the box's ubuntu-archive keyring) and the Elmer CSC PPA over https.
# This is not the pinned image: <prefix>/manifest.tsv records exactly what was installed (package, version, arch, sha256)
# so a proof run here states its own toolchain. Graders call solvers by name (ngspice, ElmerGrid, ElmerSolver) and
# import gmsh; nothing uses ngspice code models, so their absolute paths in spinit do not matter.
# usage: tools/rootless-toolchain.sh [prefix]   then: . <prefix>/env.sh
set -euo pipefail
P="${1:-$HOME/hwb-tc}"; A="$P/apt"; R="$P/root"
mkdir -p "$A/lists/partial" "$A/archives/partial" "$A/conf.d" "$A/prefs.d" "$R"
KR=/usr/share/keyrings/ubuntu-archive-keyring.gpg
cat > "$A/sources.list" <<EOF
deb [signed-by=$KR] http://archive.ubuntu.com/ubuntu noble main universe
deb [signed-by=$KR] http://archive.ubuntu.com/ubuntu noble-updates main universe
deb [signed-by=$KR] http://security.ubuntu.com/ubuntu noble-security main universe
deb [trusted=yes] https://ppa.launchpadcontent.net/elmer-csc-ubuntu/elmer-csc-ppa/ubuntu noble main
EOF
O=(-o "Dir::State=$A" -o "Dir::State::lists=$A/lists" -o "Dir::State::status=/var/lib/dpkg/status"
   -o "Dir::Cache=$A" -o "Dir::Cache::archives=$A/archives" -o "Dir::Etc::SourceList=$A/sources.list"
   -o "Dir::Etc::SourceParts=/nonexistent" -o "Dir::Etc::Parts=$A/conf.d" -o "Dir::Etc::PreferencesParts=$A/prefs.d"
   -o "Debug::NoLocking=1" -o "APT::Sandbox::User=$(id -un)" -o "Acquire::Retries=6")
PKGS=(ngspice gmsh python3-gmsh elmerfem-csc python3-numpy python3-scipy python3-h5py)
t0=$(date +%s)
apt-get "${O[@]}" -qq update
apt-get "${O[@]}" -y -qq --no-install-recommends install --download-only "${PKGS[@]}"
: > "$P/manifest.tsv"
for d in "$A"/archives/*.deb; do
  dpkg-deb -x "$d" "$R"
  printf '%s\t%s\t%s\t%s\n' "$(dpkg-deb -f "$d" Package)" "$(dpkg-deb -f "$d" Version)" \
    "$(dpkg-deb -f "$d" Architecture)" "$(sha256sum "$d" | cut -d' ' -f1)" >> "$P/manifest.tsv"
done
sort -o "$P/manifest.tsv" "$P/manifest.tsv"
sha256sum "$P/manifest.tsv" | cut -d' ' -f1 > "$P/manifest.sha256"
# Debian's alternatives links (libblas.so.3, liblapack.so.3) are made by postinst scripts, which never ran here.
L="$R/usr/lib/x86_64-linux-gnu"
LIBS="$L:$R/usr/lib"
for sub in blas lapack openblas-pthread; do [ -d "$L/$sub" ] && LIBS="$LIBS:$L/$sub"; done
cat > "$P/env.sh" <<EOF
export PATH="$R/usr/bin:\$PATH"
export LD_LIBRARY_PATH="$LIBS\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
export PYTHONPATH="$R/usr/lib/python3/dist-packages\${PYTHONPATH:+:\$PYTHONPATH}"
export ELMER_HOME="$R/usr" ELMER_LIB="$R/usr/share/elmersolver/lib"
export SPICE_SCRIPTS="$R/usr/share/ngspice/scripts"
EOF
echo "rootless toolchain: $(wc -l < "$P/manifest.tsv") packages in $(( $(date +%s) - t0 )) s, manifest $(cat "$P/manifest.sha256")"
