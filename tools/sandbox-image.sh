#!/usr/bin/env bash
# In a Tangle Sandbox run (beelink-gate, BEELINK_GATE_SANDBOX=only): make the pinned toolchain and prove it is the
# pinned image's package set. The image itself,
# ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3,
# is private and a boxed lane's Sandbox run holds no registry credential for it (401 unauthorized,
# job_y74wqc2c57d4o4qozdnw5csw); the gate refuses making images there; and a container in that run has no route to the
# box's egress gateway (tools/sandbox-probe.sh). So this runs the image's own recipe, images/toolchain-wave1b (verbatim
# from commit 4c25361e), with the downloads moved to the box, which does reach the archive:
#   1. the box's apt fetches the recipe's package indexes (the Ubuntu archive snapshot, and the Elmer PPA) into a
#      directory of its own
#   2. a container of the recipe's base image at its digest, with no network, gets those indexes; for each of the
#      recipe's install steps it lists the files it needs (apt-get --print-uris), the box's curl fetches them into a
#      shared cache, and apt installs them with --no-download
#   3. the result's /opt/hwbench/manifest.sha256 must equal the pinned image's, archived from that image in
#      proofs/applied-boards-dcdc-chain-9d11032-20261216T092041Z/; otherwise this refuses
# The published image bootstrapped ca-certificates and curl from the live archive before pinning the snapshot; variant S
# takes them from the snapshot too, and if its manifest is not the pinned one, variant L takes them from today's live
# archive. What differs from the published image besides how it was made: no downloaded .deb is left in
# /var/cache/apt/archives. It costs several minutes per run; every Sandbox run starts from an empty box. This proves the
# package set, not the image digest.
# The last line is the tag to run: hwb-toolchain:<manifest sha256 prefix>.  usage: tools/sandbox-image.sh
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
IMAGE_DIGEST=7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3
RECIPE="$ROOT/images/toolchain-wave1b"
PIN=$(cat proofs/applied-boards-dcdc-chain-9d11032-20261216T092041Z/manifest.sha256)
PPA_KEY=1FE4A88ACFEE8388A409F23A89358ABF9FB7E178
PPA_NAME=elmer-csc-ubuntu-elmer-csc-ppa
PKGS="ca-certificates curl git jq less nano procps time unzip xz-utils zstd gnupg software-properties-common build-essential python3 python3-pip python3-venv python3-numpy python3-scipy python3-h5py python3-matplotlib ngspice gmsh python3-gmsh calculix-ccx"
grep -q "$IMAGE_DIGEST" board/wave1b-20261216T114115Z/tasks.json || { echo "wave1b was not frozen on image $IMAGE_DIGEST"; exit 2; }
[ "$(sha256sum "$RECIPE/Dockerfile" | cut -d' ' -f1)" = 22205a30440280f39881c56995ddb55eefff181d441218f1670e3646a4f7e7be ] || { echo "the recipe is not the image's"; exit 2; }
command -v docker >/dev/null 2>&1 || { echo "no docker cli in this box"; exit 2; }
docker info >/dev/null 2>&1 || { echo "docker daemon is not answering"; exit 2; }
for t in apt-get curl python3; do command -v "$t" >/dev/null 2>&1 || { echo "the box lacks $t"; exit 2; }; done
BASE=$(sed -n 's/^FROM \(ubuntu:24.04@sha256:[0-9a-f]*\)$/\1/p' "$RECIPE/Dockerfile")
SNAP=$(sed -n 's/^ARG APT_SNAPSHOT=\(.*\)$/\1/p' "$RECIPE/Dockerfile")
[ -n "$BASE" ] && [ -n "$SNAP" ] || { echo "the recipe no longer pins its base and snapshot as this script reads it"; exit 2; }
HP=${HTTPS_PROXY:-${https_proxy:-}}; PP=${HTTP_PROXY:-${http_proxy:-}}
CA=$(ls /run/sidecar-agent-ca-*/NODE_EXTRA_CA_CERTS.pem 2>/dev/null | head -1)
[ -n "$HP" ] && [ -n "$PP" ] && [ -n "$CA" ] || { echo "the box's proxy or egress CA is not where this script reads it"; exit 2; }
echo "box proxies http ${PP##*://} https ${HP##*://}; egress CA present; base $BASE; snapshot $SNAP"
CTX=$(mktemp -d /tmp/hwb-image-XXXXXX)
trap 'docker rm -f hwb-make >/dev/null 2>&1; rm -rf "$CTX"' EXIT
mkdir -p "$CTX"/{lists-snap,lists-live,state,apt-cache,cache/partial}
: > "$CTX/status"; : > "$CTX/nokey.gpg"
chmod -R 777 "$CTX/cache"
t0=$(date +%s)
docker pull -q "$BASE" >/dev/null || { echo "cannot pull $BASE"; exit 4; }
echo "base pulled in $(( $(date +%s) - t0 ))s"
docker run --rm --network none "$BASE" cat /etc/apt/sources.list.d/ubuntu.sources > "$CTX/ubuntu.sources"
docker run --rm --network none "$BASE" cat /usr/share/keyrings/ubuntu-archive-keyring.gpg > "$CTX/ubuntu-archive-keyring.gpg"
sed -E "s#https?://(archive|security)\.ubuntu\.com/ubuntu/?#https://snapshot.ubuntu.com/ubuntu/${SNAP}/#g" "$CTX/ubuntu.sources" > "$CTX/snap.sources"
grep -q "snapshot.ubuntu.com/ubuntu/${SNAP}" "$CTX/snap.sources" || { echo "the snapshot rewrite did not land"; exit 2; }
cat > "$CTX/ppa.sources" <<EOF
Types: deb
URIs: https://ppa.launchpadcontent.net/${PPA_NAME}/ubuntu
Suites: noble
Components: main
Signed-By: /etc/apt/trusted.gpg.d/${PPA_NAME}.asc
EOF
curl -fsSL --retry 3 --cacert "$CA" -x "$HP" -o "$CTX/ppa.asc" "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x${PPA_KEY}" \
  && grep -q "BEGIN PGP PUBLIC KEY BLOCK" "$CTX/ppa.asc" || { echo "cannot fetch the Elmer PPA key"; exit 4; }
# install.sh's manifest step, verbatim (one line per package: name, version, arch, sha256 of its .deb; sorted)
cat > "$CTX/manifest.sh" <<'EOF'
mkdir -p /opt/hwbench
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' | sort | while IFS=$'\t' read -r pkg ver arch; do
  sha=$(apt-cache show "${pkg}:${arch}=${ver}" 2>/dev/null | awk '/^SHA256:/{print $2; exit}')
  printf '%s\t%s\t%s\t%s\n' "$pkg" "$ver" "$arch" "${sha:-unknown}"
done > /opt/hwbench/manifest.tsv
sha256sum /opt/hwbench/manifest.tsv | cut -d' ' -f1 > /opt/hwbench/manifest.sha256
EOF
cat > "$CTX/urls.py" <<'EOF'
import shlex, sys
snap = sys.argv[1]
for line in sys.stdin:
    if line.startswith("'"):
        url, name = shlex.split(line)[:2]
        fast = url.replace(f"https://snapshot.ubuntu.com/ubuntu/{snap}/", "http://archive.ubuntu.com/ubuntu/", 1)
        print(f"{fast}\t{url}\t{name}")
EOF
# 1. the indexes, fetched by the box's apt into its own directories (its keyrings must be ones it can read)
sed -E "s#^(Signed-By: *).*#\1$CTX/ubuntu-archive-keyring.gpg#" "$CTX/snap.sources" > "$CTX/box-snap.sources"
sed -E "s#^(Signed-By: *).*#\1$CTX/ppa.asc#" "$CTX/ppa.sources" > "$CTX/box-ppa.sources"
cat "$CTX/box-snap.sources" "$CTX/box-ppa.sources" > "$CTX/snap.sources"
sed -E "s#^(Signed-By: *).*#\1$CTX/ubuntu-archive-keyring.gpg#" "$CTX/ubuntu.sources" > "$CTX/live.sources"
for v in snap live; do
  t1=$(date +%s)
  apt-get -o Dir::State="$CTX/state" -o Dir::State::status="$CTX/status" -o Dir::State::lists="$CTX/lists-$v" -o Dir::Cache="$CTX/apt-cache" \
        -o Dir::Etc::SourceList="$CTX/$v.sources" -o Dir::Etc::SourceParts=/nonexistent -o Dir::Etc::Parts=/nonexistent \
        -o Dir::Etc::Trusted="$CTX/nokey.gpg" -o Dir::Etc::TrustedParts=/nonexistent -o Debug::NoLocking=1 \
        -o APT::Sandbox::User="$(id -un)" -o Acquire::http::Proxy="$PP" -o Acquire::https::Proxy="$HP" -o Acquire::https::CaInfo="$CA" \
        -o Acquire::Retries=6 -o Acquire::GzipIndexes=false -o Acquire::Languages=none -o APT::Get::List-Cleanup=0 \
        update > "$CTX/update-$v.log" 2>&1 || { tail -8 "$CTX/update-$v.log" | cut -c1-300; echo "index fetch ($v) failed"; exit 4; }
  echo "indexes ($v) in $(( $(date +%s) - t1 ))s: $(ls "$CTX/lists-$v" | grep -c Packages) Packages files"
done
fetch() {  # the --print-uris lines on stdin: the box downloads each file into the shared cache
  python3 "$CTX/urls.py" "$SNAP" > "$CTX/urls.txt"
  : > "$CTX/missing.txt"
  while IFS=$'\t' read -r fast slow name; do [ -s "$CTX/cache/$name" ] || printf '%s\t%s\t%s\n' "$fast" "$slow" "$name" >> "$CTX/missing.txt"; done < "$CTX/urls.txt"
  local n t1; n=$(wc -l < "$CTX/missing.txt"); t1=$(date +%s)
  [ "$n" = 0 ] && { echo "    all $(wc -l < "$CTX/urls.txt") files already in the cache"; return 0; }
  # each line: fast URL, original URL, file name; inside sh: $0 http proxy, $1 CA, $2 https proxy, $3 $4 $5 the line's fields
  xargs -P 8 -n 3 sh -c 'curl -fsSL --retry 3 --connect-timeout 20 -x "$0" -o "'"$CTX"'/cache/$5.part" "$3" 2>/dev/null || curl -fsSL --retry 3 --cacert "$1" -x "$2" -o "'"$CTX"'/cache/$5.part" "$4" || { echo "    fetch failed: $5"; exit 255; }; mv "'"$CTX"'/cache/$5.part" "'"$CTX"'/cache/$5"' "$PP" "$CA" "$HP" \
    < "$CTX/missing.txt" || { echo "    some files could not be fetched"; return 1; }
  echo "    fetched $n files in $(( $(date +%s) - t1 ))s"
}
step() {  # <label> <apt-get install args...>: list, fetch, install without downloading
  local label="$1" n; shift
  docker exec hwb-make apt-get -y install --no-install-recommends --print-uris "$@" 2>/dev/null | grep "^'" > "$CTX/uris.txt" || true
  n=$(wc -l < "$CTX/uris.txt"); echo "  step $label: $n files"
  fetch < "$CTX/uris.txt" || { echo "  step $label: files missing; apt says:"; docker exec hwb-make apt-get -y install --no-install-recommends --no-download "$@" 2>&1 | tail -6 | cut -c1-300; return 1; }
  docker exec -e DEBIAN_FRONTEND=noninteractive hwb-make apt-get -y install --no-install-recommends --no-download "$@" > "$CTX/install-$label.log" 2>&1 || {
    echo "  step $label: install failed:"; tail -25 "$CTX/install-$label.log" | cut -c1-300; return 1; }
}
make() {  # <S|L>: the recipe's steps in a no-network container; keeps it, as an image, when its manifest is the pinned one
  local v="$1" rc=0 t1; t1=$(date +%s)
  echo "variant $v"
  docker rm -f hwb-make >/dev/null 2>&1
  docker run -d --name hwb-make --network none -e DEBIAN_FRONTEND=noninteractive -e LANG=C.UTF-8 -e HWBENCH_TOOLCHAIN=1 -e OMP_NUM_THREADS=4 \
    -v "$CTX/lists-snap":/mnt/snap:ro -v "$CTX/lists-live":/mnt/live:ro -v "$CTX/cache":/var/cache/apt/archives "$BASE" sleep infinity >/dev/null
  docker cp "$CTX/snap.sources" hwb-make:/etc/apt/sources.list.d/ubuntu.sources
  docker cp "$CTX/ppa.sources" hwb-make:/etc/apt/sources.list.d/${PPA_NAME}-noble.sources
  docker cp "$CTX/ppa.asc" hwb-make:/etc/apt/trusted.gpg.d/${PPA_NAME}.asc
  docker cp "$RECIPE/smoke.sh" hwb-make:/opt/hwbench/smoke.sh
  docker cp "$CTX/manifest.sh" hwb-make:/opt/hwbench/manifest.sh
  docker exec hwb-make bash -c "mkdir -p /var/lib/apt/lists/partial; cp /mnt/$([ "$v" = S ] && echo snap || echo live)/* /var/lib/apt/lists/"
  if [ "$v" = L ]; then
    step bootstrap ca-certificates curl || rc=1
    docker exec hwb-make bash -c "rm -f /var/lib/apt/lists/*; cp /mnt/snap/* /var/lib/apt/lists/"
  fi
  docker exec hwb-make bash -c "echo 'Acquire::Retries \"6\";' > /etc/apt/apt.conf.d/80hwbench-retries"
  if [ $rc = 0 ]; then
    [ "$v" = S ] && { step bootstrap ca-certificates curl || rc=1; }
    step pkgs $PKGS || rc=1
    step elmer elmerfem-csc || rc=1
  fi
  if [ $rc = 0 ]; then
    docker exec hwb-make bash /opt/hwbench/manifest.sh || rc=1
    docker exec hwb-make bash -c "rm -rf /var/lib/apt/lists/*"
    docker exec hwb-make bash -c "/opt/hwbench/smoke.sh > /opt/hwbench/toolchain-versions.txt 2>&1 || { tail -5 /opt/hwbench/toolchain-versions.txt; exit 1; }" >/dev/null || {
      echo "  smoke failed:"; docker exec hwb-make tail -8 /opt/hwbench/toolchain-versions.txt | cut -c1-300; rc=1; }
    docker exec hwb-make bash -c "printf 'set ngbehavior=ltpsa\nset num_threads=4\n' > /etc/skel/.spiceinit && cp /etc/skel/.spiceinit /root/.spiceinit && mkdir -p /app" || rc=1
  fi
  [ $rc = 0 ] || { echo "variant $v failed after $(( $(date +%s) - t1 ))s"; return 1; }
  BUILT=$(docker exec hwb-make cat /opt/hwbench/manifest.sha256)
  echo "variant $v made in $(( $(date +%s) - t1 ))s: $(docker exec hwb-make sh -c 'wc -l < /opt/hwbench/manifest.tsv') packages; manifest built=$BUILT pinned=$PIN"
  [ "$BUILT" = "$PIN" ] || { echo "variant $v: not the pinned image's package set"; return 1; }
  docker commit hwb-make hwb-toolchain:sandbox >/dev/null
  docker rm -f hwb-make >/dev/null
}
make S || make L || { echo "refusing: the toolchain made here is not the pinned image's package set"; exit 3; }
docker run --rm --network none hwb-toolchain:sandbox bash -c 'export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; command -v ngspice python3; ngspice -v 2>&1 | grep -m1 ngspice-; python3 -c "import numpy, sys; print(sys.version.split()[0], \"numpy\", numpy.__version__)"; head -6 /opt/hwbench/toolchain-versions.txt'
TAG="hwb-toolchain:${PIN:0:12}"
docker tag hwb-toolchain:sandbox "$TAG"
echo "IMAGE=$TAG"
