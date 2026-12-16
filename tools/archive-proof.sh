#!/usr/bin/env bash
# Make one proof gate's results durable the moment it ends.
#   1. the full gate log and its unpacked proof-out/ go to /mnt/traces/hardware-bench/proofs/<gate-id>/ (drew-gtr-pro),
#      with a SHA256SUMS file over every artifact
#   2. the small receipts (per-instance summary.json, reference and negative grade.json, replay lines and metrics,
#      image id, toolchain versions, package manifest digest) are copied into proofs/<gate-id>/ in this repo, with the
#      SHA256SUMS of the full archive, for commit and push
# usage: tools/archive-proof.sh <gate log> [<repo proofs dir>]
set -euo pipefail
LOG="$1"
REPO_PROOFS="${2:-$(cd "$(dirname "$0")/.." && pwd)/proofs}"
GATE=$(grep -o 'gate_id=[A-Za-z0-9-]*' "$LOG" | grep -v 'gate_id=-' | head -1 | cut -d= -f2)
[ -n "$GATE" ] || GATE="run-$(basename "$LOG" .log)-$(date -u +%Y%m%dT%H%M%SZ)"  # a native or Sandbox run carries no gate id
DEST="/mnt/traces/hardware-bench/proofs/$GATE"
mkdir -p "$DEST"
cp "$LOG" "$DEST/gate.log"
grep -q "=====HWB-EXPORT-BEGIN" "$LOG" && python3 -I "$(dirname "$0")/unpack-export.py" "$LOG" "$DEST" > /dev/null
(cd "$DEST" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
R="$REPO_PROOFS/$GATE"
mkdir -p "$R"
grep -E 'beelink-gate receipt:|^\[proof|reward=|^image |^base |^manifest ' "$LOG" | grep -v '^H4sI' > "$R/gate-lines.txt" || true
cp "$DEST/SHA256SUMS" "$R/SHA256SUMS"
if [ -d "$DEST/proof-out" ]; then
  P="$DEST/proof-out"
  for f in image.txt base.txt toolchain-versions.txt manifest.tsv manifest.sha256; do [ -f "$P/$f" ] && cp "$P/$f" "$R/"; done
  (cd "$P" && find build -name summary.json -o -path '*/reference/grade.json' -o -path '*/negatives/*/grade.json' -o -name WHY.txt \
     | xargs -r tar -cf - | tar -xf - -C "$R")
  [ -d "$P/replay" ] && cp -r "$P/replay" "$R/"
fi
echo "archived $GATE: $DEST ($(wc -l < "$DEST/SHA256SUMS") files); receipts in $R"
