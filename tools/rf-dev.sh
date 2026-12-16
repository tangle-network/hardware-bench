#!/usr/bin/env bash
# RF dev loop on a Docker-capable gate host: build (or reuse the cached) toolchain image, run tools/rf_dev.py in it,
# print proof-out/ as a base64 tar between HWB-EXPORT markers (tools/unpack-export.py).
# usage: tools/rf-dev.sh <rf_dev.py args...>    e.g. tools/rf-dev.sh --seeds 1 --determinism
set -uo pipefail
cd "$(dirname "$0")/.."
IMG="hwbench-toolchain:rfdev-$$"; ROOT="$PWD"; OUT="$ROOT/proof-out"; rm -rf "$OUT"; mkdir -p "$OUT"
date -u; nproc; free -g | head -2
t0=$(date +%s)
if [ -n "${HWBENCH_DEV_BASE:-}" ]; then
  # dev only: add just the openEMS layer on top of an already-built toolchain image (unpinned; never for proofs)
  mkdir -p "$OUT/devimg"; cp images/toolchain/openems.sh "$OUT/devimg/"
  printf 'FROM %s\nCOPY openems.sh /opt/hwbench/openems.sh\nRUN /opt/hwbench/openems.sh\n' "$HWBENCH_DEV_BASE" > "$OUT/devimg/Dockerfile"
  docker build --progress=plain -t "$IMG" "$OUT/devimg" > "$OUT/image-build.log" 2>&1 || { grep -E "E:|rror" "$OUT/image-build.log" | head -40; tail -60 "$OUT/image-build.log"; exit 4; }
else
  docker build --progress=plain -t "$IMG" images/toolchain > "$OUT/image-build.log" 2>&1 || { grep -E "E:|rror|unmet|Depends" "$OUT/image-build.log" | head -40; tail -40 "$OUT/image-build.log"; exit 4; }
fi
echo "image ready in $(( $(date +%s) - t0 ))s"
docker run --rm "$IMG" cat /opt/hwbench/openems-version.txt
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$ROOT":/w -w /w "$IMG" \
  python3 tools/rf_dev.py --out /w/proof-out/dev "$@" 2>&1 | tee "$OUT/dev.log" | grep -vE '^\s*$' | tail -200
rc=${PIPESTATUS[0]}
echo "=====HWB-EXPORT-BEGIN proof-out"
tar -czf - -C "$ROOT" proof-out | base64 -w 0; echo
echo "=====HWB-EXPORT-END"
date -u
exit $rc
