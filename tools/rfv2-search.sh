#!/usr/bin/env bash
# Resumable best-known GA search for one v2 RF instance inside the pinned openEMS image (run via tools/hwb-runs.sh
# rfv2-search, under hwb-cap). Streams HWB-GEN / HWB-CHUNK / HWB-CKPT per generation and exports best.json.
# usage: tools/rfv2-search.sh <instance id> <built instance dir> [rf_search.py options...]
set -uo pipefail
cd "$(dirname "$0")/.."
ID="$1"; shift
BUILT="${1:-proof-out/build/rfv2}"; shift || true
PIN=715ce9c174d1ce3296f272d22d57af3c0afe6e0f2d446aac3cb360438cf2a34b
log() { echo "[rfv2-search-run $(date -u +%H:%M:%S)] $*"; }
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
[ -f /opt/hwbench/manifest.sha256 ] || { log "refusing: not the pinned image"; exit 2; }
[ "$(cat /opt/hwbench/manifest.sha256)" = "$PIN" ] || { log "refusing: package manifest is not the pinned image's"; exit 2; }
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
python3 -c 'import openEMS, CSXCAD'
I="$BUILT/$ID"
[ -f "$I/instance.json" ] || { log "no instance at $I"; exit 2; }
log "search $ID args=$*"
python3 research/prototype/rf_search.py --instance "$I/instance.json" --reference "$I/reference" --out "v2-work/rf-search/$ID" "$@"
rc=$?
if [ -d "v2-work/rf-search/$ID" ]; then
  echo "=====HWB-EXPORT-BEGIN v2-work/rf-search/$ID"
  tar -czf - "v2-work/rf-search/$ID" | base64 -w 0; echo
  echo "=====HWB-EXPORT-END"
fi
exit $rc
