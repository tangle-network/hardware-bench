#!/usr/bin/env bash
# In a Tangle Sandbox run (beelink-gate, BEELINK_GATE_SANDBOX=only): build the pinned toolchain from its own recipe,
# images/toolchain-wave1b (verbatim from commit 4c25361e), and prove it is the pinned image's package set. The image
# itself, ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3,
# is private and a boxed lane's Sandbox run holds no registry credential for it (401 unauthorized,
# job_y74wqc2c57d4o4qozdnw5csw), so this builds the recipe's base digest and archive snapshot through the box's egress
# proxy and refuses to go on unless the result's /opt/hwbench/manifest.sha256 equals the pinned image's, archived from
# that image in proofs/applied-boards-dcdc-chain-9d11032-20261216T092041Z/manifest.sha256. The one change to the recipe
# is the egress CA copied in and handed to install.sh (its HWBENCH_EXTRA_CA path, written for Sandbox dev runs).
# The last line is the tag to run: hwb-toolchain:<manifest sha256 prefix>.  usage: tools/sandbox-image.sh
set -uo pipefail
cd "$(dirname "$0")/.."
IMAGE_DIGEST=7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3
RECIPE=images/toolchain-wave1b
PIN=$(cat proofs/applied-boards-dcdc-chain-9d11032-20261216T092041Z/manifest.sha256)
grep -q "$IMAGE_DIGEST" board/wave1b-20261216T114115Z/tasks.json || { echo "wave1b was not frozen on image $IMAGE_DIGEST"; exit 2; }
[ "$(sha256sum "$RECIPE/Dockerfile" | cut -d' ' -f1)" = 22205a30440280f39881c56995ddb55eefff181d441218f1670e3646a4f7e7be ] || { echo "$RECIPE is not the image's recipe"; exit 2; }
command -v docker >/dev/null 2>&1 || { echo "no docker cli in this box"; exit 2; }
docker info >/dev/null 2>&1 || { echo "docker daemon is not answering"; exit 2; }
BASE=$(sed -n 's/^FROM \(ubuntu:24.04@sha256:[0-9a-f]*\)$/\1/p' "$RECIPE/Dockerfile")
[ -n "$BASE" ] || { echo "$RECIPE/Dockerfile no longer pins its base as this script reads it"; exit 2; }
CA=$(ls /run/sidecar-agent-ca-*/NODE_EXTRA_CA_CERTS.pem 2>/dev/null | head -1)
CTX=$(mktemp -d /tmp/hwb-image-XXXXXX)
cp "$RECIPE/install.sh" "$RECIPE/smoke.sh" "$CTX/"
[ -n "$CA" ] && cp "$CA" "$CTX/egress-ca.pem"
# the recipe with one line added (the CA) and HWBENCH_EXTRA_CA on install.sh's RUN line
sed -e "s#^COPY install.sh /opt/hwbench/install.sh\$#COPY egress-ca.pem /egress-ca.pem\nCOPY install.sh /opt/hwbench/install.sh#" \
    -e "s#^RUN APT_SNAPSHOT=\"\${APT_SNAPSHOT}\" /opt/hwbench/install.sh\$#RUN APT_SNAPSHOT=\"\${APT_SNAPSHOT}\" HWBENCH_EXTRA_CA=/egress-ca.pem /opt/hwbench/install.sh#" \
    "$RECIPE/Dockerfile" > "$CTX/Dockerfile"
diff "$RECIPE/Dockerfile" "$CTX/Dockerfile" > "$CTX/dockerfile.diff"
[ "$(grep -c '^[<>]' "$CTX/dockerfile.diff")" = 3 ] || { echo "recipe edit did not land as expected:"; cat "$CTX/dockerfile.diff"; exit 2; }
ARGS=()
for v in http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY; do [ -n "${!v:-}" ] && ARGS+=(--build-arg "$v=${!v}"); done
echo "proxy build args ${#ARGS[@]}; egress CA $([ -n "$CA" ] && echo present || echo none); base $BASE"
t0=$(date +%s)
docker build --progress=plain "${ARGS[@]}" -t hwb-toolchain:sandbox "$CTX" > "$CTX/build.log" 2>&1 || {
  echo "image build failed after $(( $(date +%s) - t0 ))s:"
  grep -v -E '^#[0-9]+ (\[internal\|sha256:|extracting|resolve|DONE|CACHED|transferring|\.\.\.)' "$CTX/build.log" | tail -40 | cut -c1-400
  rm -rf "$CTX"; exit 4; }
echo "image built in $(( $(date +%s) - t0 ))s"
BUILT=$(docker run --rm hwb-toolchain:sandbox cat /opt/hwbench/manifest.sha256)
echo "manifest built=$BUILT pinned=$PIN"
[ "$BUILT" = "$PIN" ] || { echo "refusing: the rebuilt image's package manifest is not the pinned image's"; rm -rf "$CTX"; exit 3; }
docker run --rm hwb-toolchain:sandbox bash -c 'export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; command -v ngspice python3; ngspice -v 2>&1 | grep -m1 ngspice-; python3 -c "import numpy, sys; print(sys.version.split()[0], \"numpy\", numpy.__version__)"; wc -l < /opt/hwbench/manifest.tsv'
TAG="hwb-toolchain:${PIN:0:12}"
docker tag hwb-toolchain:sandbox "$TAG"
rm -rf "$CTX"
echo "IMAGE=$TAG"
