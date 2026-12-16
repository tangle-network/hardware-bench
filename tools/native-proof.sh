#!/usr/bin/env bash
# Proof run without Docker: in a box built from images/toolchain/install.sh (the board runner's snapshot), or in a plain
# Tangle Sandbox box, where tools/rootless-toolchain.sh installs the solvers into a prefix first.
#   1. record the box's package manifest and toolchain versions
#   2. generate instances (reference must pass, every negative control must fail)
#   3. export them as Harbor tasks
#   4. replay each task the way the checker box runs it: copy environment/app to /app, run solution/solve.sh (reference)
#      or copy a negative control's files into /app/design, copy tests/ to /tests, run tests/test.sh, read
#      /logs/verifier/reward.txt. Each replay starts from empty directories; without root they sit under proof-out/box.
#   5. print the results as a base64 tar between HWB-EXPORT markers (tools/archive-proof.sh reads it)
# usage (from the repo root): tools/native-proof.sh dcdc:1-4 chain:1-3
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
OUT="$ROOT/proof-out"
rm -rf "$OUT"; mkdir -p "$OUT/replay"
date -u; nproc
log() { echo "[proof $(date -u +%H:%M:%S)] $*"; }
if [ -f /opt/hwbench/manifest.sha256 ]; then
  # The image's solvers, not the box's: a Tangle Sandbox box puts /nix/profile first and installs other versions
  # (ngspice-45, a Python without gmsh) on first use. Refuse to run if anything still resolves elsewhere.
  export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
  for t in python3 ngspice gmsh ElmerGrid ElmerSolver; do
    w=$(command -v "$t"); echo "toolchain $t=$w"
    case "$w" in /usr/bin/*|/usr/local/bin/*) ;; *) echo "refusing: $t is not the image's ($w)"; exit 2 ;; esac
  done
  python3 -c 'import gmsh, numpy, scipy' || { echo "refusing: image python lacks gmsh/numpy/scipy"; exit 2; }
  cp /opt/hwbench/manifest.tsv /opt/hwbench/manifest.sha256 "$OUT/"
  echo "manifest $(cat "$OUT/manifest.sha256") packages $(wc -l < "$OUT/manifest.tsv") (image install.sh)"
else
  # No install.sh build here (a Sandbox box: uid 1000, no root): install the solvers into a prefix.
  TC="${HWBENCH_TC:-$HOME/hwb-tc}"
  bash tools/rootless-toolchain.sh "$TC" || { echo "rootless toolchain failed"; exit 2; }
  . "$TC/env.sh"
  cp "$TC/manifest.tsv" "$TC/manifest.sha256" "$OUT/"
  echo "manifest $(cat "$OUT/manifest.sha256") packages $(wc -l < "$OUT/manifest.tsv") (rootless, not the image)"
fi
bash images/toolchain/smoke.sh > "$OUT/toolchain-versions.txt" 2>&1; echo "smoke exit $?"
WORK="${HWBENCH_WORK:-${TMPDIR:-/tmp}/hwb-proof-$$}"; mkdir -p "$WORK"
echo "disk at start: $(df -h --output=avail,size "$WORK" | tail -1) under $WORK; $(df -h --output=avail "$ROOT" | tail -1) under $ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" HWBENCH_THREADS="$(nproc)"
rc=0
for spec in "$@"; do
  fam="${spec%%:*}"; seeds="${spec#*:}"
  case "$fam" in dcdc) pkg=power ;; *) pkg="$fam" ;; esac
  mkdir -p "$OUT/build/$fam"
  log "generate $fam seeds $seeds"
  python3 -c 'import sys
for p in sys.argv[1].split(","):
    a,_,b=p.partition("-"); print("\n".join(map(str,range(int(a),int(b or a)+1))))' "$seeds" \
    | xargs -P "${HWBENCH_GEN_PAR:-2}" -I{} sh -c "python3 -m hwbench.$pkg.generate --seeds {} --out '$OUT/build/$fam' --work '$WORK/gen-$fam-{}' > '$OUT/build/$fam/gen-{}.log' 2>&1; rm -rf '$WORK/gen-$fam-{}'"
  log "generated $fam; disk $(df -h --output=avail,pcent "$WORK" | tail -1)"
  python3 -m hwbench.$pkg.harbor_export --built "$OUT/build/$fam" --out "$OUT/tasks/$fam" --image native || rc=1
done

# The checker box runs tests/test.sh against /app, /tests and /logs. Without root those absolute paths are rebased
# under $OUT/box; the grader command and its inputs are otherwise the same.
if [ "$(id -u)" = 0 ]; then B=""; else B="$OUT/box"; fi
rebase() { sed -e "s#/tests#$B/tests#g" -e "s#/logs#$B/logs#g" -e "s#/app#$B/app#g" \
  -e 's#^export PYTHONPATH=\([^ ]*\)#export PYTHONPATH=\1${PYTHONPATH:+:$PYTHONPATH}#' "$1" > "$2"; }  # keep the rootless solver path
replay() {  # <task dir> <design dir or "solution"> <label>
  local task="$1" src="$2" label="$3" t0 ec reward
  rm -rf "$B/app" "$B/tests" "$B/logs" "$B/solution"; mkdir -p "$B/app/design" "$B/logs"
  cp -r "$task/environment/app/." "$B/app/"
  if [ "$src" = solution ]; then
    cp -r "$task/solution" "$B/solution"; rebase "$task/solution/solve.sh" "$B/solution/solve.sh"; bash "$B/solution/solve.sh"
  else cp -r "$src/." "$B/app/design/"; fi
  cp -r "$task/tests" "$B/tests"; rebase "$task/tests/test.sh" "$B/tests/test.sh"
  t0=$(date +%s)
  (cd / && CHECKER_SANDBOX_ID="${CHECKER_SANDBOX_ID:-native-replay}" bash "$B/tests/test.sh") > "$OUT/replay/$label.log" 2>&1; ec=$?
  reward=$(tr -d '\n' < "$B/logs/verifier/reward.txt" 2>/dev/null)
  cp "$B/logs/verifier/metrics.json" "$OUT/replay/$label.metrics.json" 2>/dev/null
  echo "$label exit=$ec reward=${reward:-none} wall=$(( $(date +%s) - t0 ))s"
}
log "replay"
for task in "$OUT"/tasks/*/*/; do
  task="${task%/}"; id=$(basename "$task"); fam=$(basename "$(dirname "$task")")
  r=$(replay "$task" solution "$id.reference"); echo "$r"; [[ "$r" == *"reward=1"* ]] || rc=1
  for nd in $(ls -d "$OUT/build/$fam/$id/negatives/"*/ 2>/dev/null | head -"${HWBENCH_NEG_REPLAY:-1}"); do
    nd="${nd%/}"; r=$(replay "$task" "$nd" "$id.neg.$(basename "$nd")"); echo "$r"; [[ "$r" == *"reward=0"* ]] || rc=1
  done
done
rm -rf "$B/app" "$B/tests" "$B/logs" "$B/solution" "$WORK"
# determinism: the replay re-simulates each reference from scratch; its worst margin must equal the generator's
python3 - "$OUT" <<'EOF' | tee "$OUT/determinism.txt"
import json, sys
from pathlib import Path
out = Path(sys.argv[1])
for s in sorted(out.glob("build/*/*/summary.json")):
    d = json.loads(s.read_text())
    m = out / "replay" / f"{d['id']}.reference.metrics.json"
    if m.is_file():
        r = json.loads(m.read_text())
        print(f"determinism {d['id']} generator={d['reference_worst_margin']} replay={r['worst_margin']} "
              f"same={d['reference_worst_margin'] == r['worst_margin']}")
EOF

echo "=====HWB-EXPORT-BEGIN proof-out"
tar -czf - -C "$ROOT" proof-out | base64 -w 0; echo
echo "=====HWB-EXPORT-END"
date -u
exit $rc
