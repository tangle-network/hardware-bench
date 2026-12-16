#!/usr/bin/env bash
# Proof run without Docker, for a box already built from images/toolchain/install.sh (the board runner's Sandbox snapshot).
#   1. record the box's package manifest and toolchain versions
#   2. generate instances (reference must pass, every negative control must fail)
#   3. export them as Harbor tasks
#   4. replay each task the way the checker box runs it: copy environment/app to /app, run solution/solve.sh (reference)
#      or copy a negative control's files into /app/design, copy tests/ to /tests, run tests/test.sh, read
#      /logs/verifier/reward.txt. Needs root for /app, /tests and /logs; each replay starts from empty directories.
#   5. print the results as a base64 tar between HWB-EXPORT markers (tools/archive-proof.sh reads it)
# usage (as root, from the repo root): tools/native-proof.sh dcdc:1-4 chain:1-3
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
OUT="$ROOT/proof-out"
rm -rf "$OUT"; mkdir -p "$OUT/replay"
date -u; nproc
log() { echo "[proof $(date -u +%H:%M:%S)] $*"; }
[ -f /opt/hwbench/manifest.sha256 ] && cp /opt/hwbench/manifest.tsv /opt/hwbench/manifest.sha256 "$OUT/" \
  && echo "manifest $(cat "$OUT/manifest.sha256") packages $(wc -l < "$OUT/manifest.tsv")"
bash images/toolchain/smoke.sh > "$OUT/toolchain-versions.txt" 2>&1; echo "smoke exit $?"
export PYTHONPATH="$ROOT" HWBENCH_THREADS="$(nproc)"
rc=0
for spec in "$@"; do
  fam="${spec%%:*}"; seeds="${spec#*:}"
  case "$fam" in dcdc) pkg=power ;; *) pkg="$fam" ;; esac
  mkdir -p "$OUT/build/$fam"
  log "generate $fam seeds $seeds"
  python3 -c 'import sys
for p in sys.argv[1].split(","):
    a,_,b=p.partition("-"); print("\n".join(map(str,range(int(a),int(b or a)+1))))' "$seeds" \
    | xargs -P "${HWBENCH_GEN_PAR:-2}" -I{} sh -c "python3 -m hwbench.$pkg.generate --seeds {} --out '$OUT/build/$fam' --work /tmp/hwb-gen-$fam-{} > '$OUT/build/$fam/gen-{}.log' 2>&1"
  log "generated $fam"
  python3 -m hwbench.$pkg.harbor_export --built "$OUT/build/$fam" --out "$OUT/harbor/$fam" --image native || rc=1
done

replay() {  # <task dir> <design dir or "solution"> <label>
  local task="$1" src="$2" label="$3" t0 ec reward
  rm -rf /app /tests /logs /solution; mkdir -p /app /logs
  cp -r "$task/environment/app/." /app/; mkdir -p /app/design
  if [ "$src" = solution ]; then cp -r "$task/solution" /solution && bash /solution/solve.sh
  else cp -r "$src/." /app/design/; fi
  cp -r "$task/tests" /tests
  t0=$(date +%s)
  (cd / && CHECKER_SANDBOX_ID="${CHECKER_SANDBOX_ID:-native-replay}" bash /tests/test.sh) > "$OUT/replay/$label.log" 2>&1; ec=$?
  reward=$(tr -d '\n' < /logs/verifier/reward.txt 2>/dev/null)
  cp /logs/verifier/metrics.json "$OUT/replay/$label.metrics.json" 2>/dev/null
  echo "$label exit=$ec reward=${reward:-none} wall=$(( $(date +%s) - t0 ))s"
}
log "replay"
for task in "$OUT"/harbor/*/*/; do
  task="${task%/}"; id=$(basename "$task"); fam=$(basename "$(dirname "$task")")
  r=$(replay "$task" solution "$id.reference"); echo "$r"; [[ "$r" == *"reward=1"* ]] || rc=1
  for nd in $(ls -d "$OUT/build/$fam/$id/negatives/"*/ 2>/dev/null | head -"${HWBENCH_NEG_REPLAY:-1}"); do
    nd="${nd%/}"; r=$(replay "$task" "$nd" "$id.neg.$(basename "$nd")"); echo "$r"; [[ "$r" == *"reward=0"* ]] || rc=1
  done
done
rm -rf /app /tests /logs /solution
echo "=====HWB-EXPORT-BEGIN proof-out"
tar -czf - -C "$ROOT" proof-out | base64 -w 0; echo
echo "=====HWB-EXPORT-END"
date -u
exit $rc
