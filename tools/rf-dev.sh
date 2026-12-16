#!/usr/bin/env bash
# RF dev loop on a Docker-capable gate host: build (or reuse the cached) toolchain image, run tools/rf_dev.py in it,
# print proof-out/ as a base64 tar between HWB-EXPORT markers (tools/unpack-export.py).
# usage: tools/rf-dev.sh <rf_dev.py args...>    e.g. tools/rf-dev.sh --seeds 1 --determinism
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"; OUT="$ROOT/proof-out"; rm -rf "$OUT"; mkdir -p "$OUT"
date -u; nproc; free -g | head -2
t0=$(date +%s)
docker build --progress=plain -t hwbench-toolchain:proof images/toolchain > "$OUT/image-build.log" 2>&1 || { tail -60 "$OUT/image-build.log"; exit 4; }
echo "image ready in $(( $(date +%s) - t0 ))s"
docker run --rm hwbench-toolchain:proof bash -c 'dpkg -l openems python3-openems python3-csxcad | tail -3'
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$ROOT":/w -w /w hwbench-toolchain:proof \
  python3 tools/rf_dev.py --out /w/proof-out/dev "$@" 2>&1 | tee "$OUT/dev.log" | grep -vE '^\s*$' | tail -200
rc=${PIPESTATUS[0]}
echo "=====HWB-EXPORT-BEGIN proof-out"
tar -czf - -C "$ROOT" proof-out | base64 -w 0; echo
echo "=====HWB-EXPORT-END"
date -u
exit $rc
