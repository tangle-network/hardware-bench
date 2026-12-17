#!/usr/bin/env bash
# From a lane that holds the tangle CLI's login (an unboxed one): one fresh Tangle Sandbox per job, made from the pinned
# toolchain image by its digest, named hwb-<job>, running this repository at this commit; `tangle sandbox run` streams the
# job's output, writes a receipt and deletes the Sandbox when the command ends. A boxed lane cannot do this itself (its
# box and its beelink-gate Sandbox runs hold no tangle credential: tools/sandbox-auth-probe.sh), so hardware-bench-2 hands
# these runs to its parent lane with v2-tools/hwb-handoff.sh.
#   tools/hwb-runs.sh prepare <out>                        the frozen instances and the 100 agent designs re-graded on the image
#   tools/hwb-runs.sh search <out> <evaluations> <id>...   one NSGA-II search per frozen DC-DC instance (12 CPUs, 32 GB)
#   tools/hwb-runs.sh rfv2-proof <out> [seeds]             generate + Harbor-replay the v2 RF family (default 101-104)
#   tools/hwb-runs.sh rfv2-search <out> <built> <gens> <id>...  resumable best-known GA search per v2 RF instance
#   tools/hwb-runs.sh list                                 this owner's hwb-* boxes and jobs
# Each job writes <out>/logs/<job>.log (the job's output, then the CLI's own lines) and <out>/receipts/<job>.json; jobs
# start detached and queue for the search pool's slots (hwb-cap); the Sandbox job API caps a job at 6 h. The image is passed only as the digest written here, checked against the pattern the lead
# named, never from an environment variable; HWB_CAPACITY (standard) and HWB_CPU (12) may be set. Boxes run on
# Firecracker by default (HWB_RUNTIME=firecracker); Docker requires an explicit HWB_RUNTIME=docker.
set -uo pipefail
cd "$(dirname "$0")/.."
IMAGE=ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3
IMAGE_RF=ghcr.io/tangle-network/hardware-bench-toolchain@sha256:b99fec95fb251ad9218bec8c83d7b80b6bf19d0e9528066b5745dc7a7c594957
RUNTIME="${HWB_RUNTIME:-firecracker}"
log() { echo "[runs $(date -u +%H:%M:%S)] $*"; }
check() {
  local img="${1:-$IMAGE}" board="${2:-board/wave1b-20261216T114115Z/tasks.json}"
  [[ "$img" =~ ^[a-z0-9./_-]+@sha256:[0-9a-f]{64}$ ]] || { log "refusing: the image is not repository@sha256:<64 hex>"; exit 2; }
  case "$RUNTIME" in firecracker|docker) ;; *) log "refusing: HWB_RUNTIME must be firecracker or docker (got '$RUNTIME')"; exit 2 ;; esac
  grep -q "$(echo "$img" | cut -d@ -f2)" "$board" || { log "refusing: $board was not frozen on this image"; exit 2; }
  command -v tangle >/dev/null 2>&1 || { log "no tangle CLI here"; exit 2; }
  # every box passes the hardware cap (tools/hwb-cap.sh; lead 2c3ccc95 after the 17 Dec us1 incident)
  command -v hwb-cap >/dev/null 2>&1 || { log "refusing before any create: hwb-cap is not installed"; exit 78; }
  tangle auth status >/dev/null 2>&1 || { log "the tangle CLI is not logged in here"; exit 2; }
}
SHA=$(git rev-parse HEAD)
[ -z "$(git status --porcelain --untracked-files=no)" ] || { log "commit first: the archive is this commit"; exit 2; }
TREE="${HWB_TREE:-/tmp/hwb-tree-$(id -u)-$SHA.tgz}"
[ -f "$TREE" ] || git archive --format=tgz -o "$TREE" "$SHA" || exit 2
log "tree $TREE sha256 $(sha256sum "$TREE" | cut -c1-16) of $SHA ($(du -h "$TREE" | cut -f1))"
IN_BOX='cd "$(dirname "$(find / -name prototype-search.sh -path "*/tools/*" -not -path "/proc/*" 2>/dev/null | head -1)")/.." && exec'
job() {  # <name> <timeout> <command...>
  local name="$1" to="$2" out="$3"; shift 3
  case "$RUNTIME" in firecracker|docker) ;; *) log "refusing: HWB_RUNTIME must be firecracker or docker (got '$RUNTIME')"; exit 2 ;; esac
  mkdir -p "$out/logs" "$out/receipts"
  log "start hwb-$name runtime=$RUNTIME: $*"
  nohup hwb-cap run --pool search --label "hwb-$name" -- tangle sandbox run --runtime "$RUNTIME" --archive "$TREE" --environment "${JOB_IMAGE:-$IMAGE}" --cpu "${HWB_CPU:-12}" --memory 32768 --timeout "$to" \
    --capacity "${HWB_CAPACITY:-standard}" \
    --no-cache --name "hwb-$name" --receipt "$out/receipts/$name.json" -- "$@" > "$out/logs/$name.log" 2>&1 &
  echo "hwb-$name launcher pid $! log $out/logs/$name.log"
}
case "${1:-}" in
  prepare)
    check; mkdir -p "$2"; OUT=$(cd "$2" && pwd)
    job prepare 2h "$OUT" bash -c "$IN_BOX bash tools/prototype-prepare.sh"
    ;;
  search)
    check; mkdir -p "$2"; OUT=$(cd "$2" && pwd); EVALS="$3"; shift 3
    for id in "$@"; do
      grep -q "\"id\": \"$id\"" research/wave1-dcdc-instances/frozen-tasks.json || { log "no frozen instance $id"; exit 2; }
      job "$id" 6h "$OUT" bash -c "$IN_BOX bash tools/prototype-search.sh $id --pop 100 --evaluations $EVALS --workers 12 --max-hours 5.5"
    done
    ;;
  rfv2-proof)
    check "$IMAGE_RF" board/wave1c-rf-20261216T150845Z/tasks.json
    mkdir -p "$2"; OUT=$(cd "$2" && pwd); SEEDS="${3:-101-104}"
    JOB_IMAGE="$IMAGE_RF" job rfv2-proof 6h "$OUT" bash -c "$IN_BOX bash tools/rfv2-proof.sh $SEEDS"
    ;;
  rfv2-search)
    check "$IMAGE_RF" board/wave1c-rf-20261216T150845Z/tasks.json
    mkdir -p "$2"; OUT=$(cd "$2" && pwd); BUILT="$3"; GENS="$4"; shift 4
    for id in "$@"; do
      JOB_IMAGE="$IMAGE_RF" job "rfv2-search-$id" 6h "$OUT" bash -c "$IN_BOX bash tools/rfv2-search.sh $id $BUILT --generations $GENS --workers 6"
    done
    ;;
  list)
    check; tangle sandbox list --json 2>&1 | python3 -c '
import json, sys
t = sys.stdin.read()
try:
    d = json.loads(t)
except ValueError:
    print(t[:800]); sys.exit()
items = d if isinstance(d, list) else (d.get("sandboxes") or d.get("items") or d.get("data") or [])
for b in items:
    print(" ", b.get("name"), b.get("id") or b.get("sandboxId"), b.get("status") or b.get("state"))
print(len(items), "boxes in all")'
    ;;
  *) sed -n 2,15p "$0"; exit 2 ;;
esac
