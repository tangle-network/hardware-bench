#!/usr/bin/env bash
# In a Tangle Sandbox run (beelink-gate, BEELINK_GATE_SANDBOX=only): make the pinned toolchain and prove it is the
# pinned image's package set. The image itself,
# ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3,
# is private and a boxed lane's Sandbox run holds no registry credential for it (401 unauthorized,
# job_y74wqc2c57d4o4qozdnw5csw), and a Sandbox run's rootless daemon does not make images (the gate refuses it). So this
# runs the image's own recipe, images/toolchain-wave1b (verbatim from commit 4c25361e), inside a container of its base
# image at its digest, through the box's egress proxy (install.sh's HWBENCH_EXTRA_CA path, written for Sandbox runs),
# commits that container as the run's toolchain image and refuses to go on unless its /opt/hwbench/manifest.sha256
# equals the pinned image's, archived from that image in proofs/applied-boards-dcdc-chain-9d11032-20261216T092041Z/.
# It costs a few minutes per run; every Sandbox run starts from an empty box.
# The last line is the tag to run: hwb-toolchain:<manifest sha256 prefix>.  usage: tools/sandbox-image.sh
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
IMAGE_DIGEST=7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3
RECIPE="$ROOT/images/toolchain-wave1b"
PIN=$(cat proofs/applied-boards-dcdc-chain-9d11032-20261216T092041Z/manifest.sha256)
grep -q "$IMAGE_DIGEST" board/wave1b-20261216T114115Z/tasks.json || { echo "wave1b was not frozen on image $IMAGE_DIGEST"; exit 2; }
[ "$(sha256sum "$RECIPE/Dockerfile" | cut -d' ' -f1)" = 22205a30440280f39881c56995ddb55eefff181d441218f1670e3646a4f7e7be ] || { echo "the recipe is not the image's"; exit 2; }
command -v docker >/dev/null 2>&1 || { echo "no docker cli in this box"; exit 2; }
docker info >/dev/null 2>&1 || { echo "docker daemon is not answering"; exit 2; }
BASE=$(sed -n 's/^FROM \(ubuntu:24.04@sha256:[0-9a-f]*\)$/\1/p' "$RECIPE/Dockerfile")
SNAP=$(sed -n 's/^ARG APT_SNAPSHOT=\(.*\)$/\1/p' "$RECIPE/Dockerfile")
[ -n "$BASE" ] && [ -n "$SNAP" ] || { echo "the recipe no longer pins its base and snapshot as this script reads them"; exit 2; }
CA=$(ls /run/sidecar-agent-ca-*/NODE_EXTRA_CA_CERTS.pem 2>/dev/null | head -1)
ENV=(-e DEBIAN_FRONTEND=noninteractive -e LANG=C.UTF-8 -e HWBENCH_TOOLCHAIN=1 -e OMP_NUM_THREADS=4)
for v in http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY; do [ -n "${!v:-}" ] && ENV+=(-e "$v"); done
[ -n "$CA" ] && ENV+=(-e HWBENCH_EXTRA_CA=/egress-ca.pem -v "$CA":/egress-ca.pem:ro)
echo "proxy vars passed ${#ENV[@]}; egress CA $([ -n "$CA" ] && echo present || echo none); base $BASE; snapshot $SNAP"
docker pull -q "$BASE" >/dev/null || { echo "cannot pull $BASE through the box's proxy"; exit 4; }
# make <bootstrap 0|1>: one container runs the recipe; 1 first installs ca-certificates and curl from the live archive the
# way the recipe does where it has a CA bundle from the start (the published image was made that way).
make() {
  local boot="$1" cid rc t0
  cid=$(docker run "${ENV[@]}" -v "$RECIPE/install.sh":/opt/hwbench/install.sh:ro -v "$RECIPE/smoke.sh":/opt/hwbench/smoke.sh:ro \
        "$BASE" bash -c "set -o pipefail
          [ $boot = 1 ] && { apt-get update && apt-get install -y --no-install-recommends ca-certificates curl; }
          APT_SNAPSHOT=$SNAP /opt/hwbench/install.sh && /opt/hwbench/smoke.sh > /opt/hwbench/toolchain-versions.txt 2>&1")
  t0=$(date +%s); rc=$(docker wait "$cid")
  if [ "$rc" != 0 ]; then
    echo "recipe failed (bootstrap $boot) after $(( $(date +%s) - t0 ))s, exit $rc:"; docker logs --tail 30 "$cid" 2>&1 | cut -c1-400; docker rm -f "$cid" >/dev/null; return 1
  fi
  echo "recipe ran (bootstrap $boot) in $(( $(date +%s) - t0 ))s"
  docker commit "$cid" hwb-toolchain:sandbox >/dev/null; docker rm -f "$cid" >/dev/null
  BUILT=$(docker run --rm hwb-toolchain:sandbox cat /opt/hwbench/manifest.sha256)
  echo "manifest built=$BUILT pinned=$PIN"
  [ "$BUILT" = "$PIN" ]
}
make 0 || make 1 || { echo "refusing: the toolchain made here is not the pinned image's package set"; docker rmi -f hwb-toolchain:sandbox >/dev/null 2>&1; exit 3; }
docker run --rm hwb-toolchain:sandbox bash -c 'export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; command -v ngspice python3; ngspice -v 2>&1 | grep -m1 ngspice-; python3 -c "import numpy, sys; print(sys.version.split()[0], \"numpy\", numpy.__version__)"; wc -l < /opt/hwbench/manifest.tsv'
docker run --rm hwb-toolchain:sandbox cat /opt/hwbench/toolchain-versions.txt | head -6
TAG="hwb-toolchain:${PIN:0:12}"
docker tag hwb-toolchain:sandbox "$TAG"
echo "IMAGE=$TAG"
