#!/usr/bin/env bash
# Proof of the v2 RF inverse-design family inside the pinned openEMS toolchain image (run by the parent lane via
# tools/hwb-runs.sh rfv2-proof, which creates a fresh hwb- Tangle Sandbox under hwb-cap).
#   1. refuse unless the box is the pinned toolchain and openEMS is the image's
#   2. generate rfv2 instances (reference feasible with gap 0; every negative control scores 0)
#   3. export Harbor tasks and check /app/spec.json leaks no hidden Q_best
#   4. replay each task from scratch as the checker box does: reference twice (reward 0, bit-identical metrics)
#      and every negative control (reward 0); record per-run and total grade wall times
# usage (from repo root): bash tools/rfv2-proof.sh [seeds, default 101-104]
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
SEEDS="${1:-101-104}"
IMAGE=ghcr.io/tangle-network/hardware-bench-toolchain@sha256:b99fec95fb251ad9218bec8c83d7b80b6bf19d0e9528066b5745dc7a7c594957
PIN=715ce9c174d1ce3296f272d22d57af3c0afe6e0f2d446aac3cb360438cf2a34b
OUT="$ROOT/proof-out"
rm -rf "$OUT"; mkdir -p "$OUT/replay"
log() { echo "[rfv2-proof $(date -u +%H:%M:%S)] $*"; }
date -u; nproc
[ -f /opt/hwbench/manifest.sha256 ] || { log "refusing: not the pinned image (no /opt/hwbench/manifest.sha256)"; exit 2; }
[ "$(cat /opt/hwbench/manifest.sha256)" = "$PIN" ] || { log "refusing: package manifest is not the pinned image's"; exit 2; }
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
python3 -c 'import openEMS, CSXCAD; assert openEMS.__file__.startswith(("/usr/lib", "/usr/local/lib")), openEMS.__file__' \
  || { log "refusing: openEMS is not the image's"; exit 2; }
cp /opt/hwbench/manifest.tsv /opt/hwbench/manifest.sha256 "$OUT/"
{ git rev-parse HEAD 2>/dev/null || true; python3 -c 'import openEMS; print(openEMS.__file__)'; } > "$OUT/toolchain.txt"
export PYTHONPATH="$ROOT" HWBENCH_THREADS="$(nproc)"
WORK="${TMPDIR:-/tmp}/hwb-rfv2-proof-$$"; mkdir -p "$WORK"

log "generate rfv2 seeds $SEEDS"
rc=0
python3 - "$SEEDS" <<'EOF' | xargs -P "${HWBENCH_GEN_PAR:-2}" -I{} bash -c \
  "python3 -m hwbench.rfv2.generate --seeds {} --out '$OUT/build/rfv2' --work '$WORK/gen-{}' > '$OUT/build/gen-{}.log' 2>&1 || echo 'seed {} FAILED'"
import sys
for part in sys.argv[1].split(","):
    a, _, b = part.partition("-")
    print("\n".join(map(str, range(int(a), int(b or a) + 1))))
EOF
for f in "$OUT"/build/gen-*.log; do
  grep -hE 'Traceback|no usable reference' "$f" | head -5 && rc=1
done
compgen -G "$OUT/build/rfv2/*/summary.json" > /dev/null || { log "no instances generated"; exit 2; }

python3 -m hwbench.rfv2.harbor_export --built "$OUT/build/rfv2" --out "$OUT/tasks/rfv2" --image "$IMAGE" || rc=1

if [ "$(id -u)" = 0 ]; then B=""; else B="$OUT/box"; fi
rebase() { sed -e "s#/tests#$B/tests#g" -e "s#/logs#$B/logs#g" -e "s#/app#$B/app#g" "$1" > "$2"; }
replay() {
  local task="$1" src="$2" label="$3" t0 ec reward
  rm -rf "$B/app" "$B/tests" "$B/logs" "$B/solution"; mkdir -p "$B/app/design" "$B/logs"
  cp -r "$task/environment/app/." "$B/app/"
  if [ "$src" = solution ]; then
    cp -r "$task/solution" "$B/solution"; rebase "$task/solution/solve.sh" "$B/solution/solve.sh"; bash "$B/solution/solve.sh"
  else cp -r "$src/." "$B/app/design/"; fi
  cp -r "$task/tests" "$B/tests"; rebase "$task/tests/test.sh" "$B/tests/test.sh"
  t0=$(date +%s)
  (cd / && CHECKER_SANDBOX_ID="${CHECKER_SANDBOX_ID:-rfv2-proof}" bash "$B/tests/test.sh") > "$OUT/replay/$label.log" 2>&1; ec=$?
  reward=$(tr -d '\n' < "$B/logs/verifier/reward.txt" 2>/dev/null)
  cp "$B/logs/verifier/metrics.json" "$OUT/replay/$label.metrics.json" 2>/dev/null
  echo "$label exit=$ec reward=${reward:-none} wall=$(( $(date +%s) - t0 ))s"
  rm -rf "$B/app" "$B/tests" "$B/logs" "$B/solution"
}

log "Harbor-style replay"
for task in "$OUT"/tasks/rfv2/*/; do
  task="${task%/}"; id=$(basename "$task")
  r=$(replay "$task" solution "$id.reference.1"); echo "$r"
  [[ "$r" == *"exit=0 reward=0.000000000"* ]] || rc=1
  r2=$(replay "$task" solution "$id.reference.2"); echo "$r2"
  [[ "$r2" == *"exit=0 reward=0.000000000"* ]] || rc=1
  for nd in "$OUT/build/rfv2/$id/negatives"/*/; do
    nd="${nd%/}"; rn=$(replay "$task" "$nd" "$id.neg.$(basename "$nd")"); echo "$rn"
    [[ "$rn" == *"exit=0 reward=0.000000000"* ]] || rc=1
  done
done

log "checking hidden fields, determinism and grade times"
python3 - "$OUT" <<'EOF' | tee "$OUT/determinism.txt"
import json, sys
from pathlib import Path
out = Path(sys.argv[1])
bad = 0
for s in sorted(out.glob("build/rfv2/*/summary.json")):
    d = json.loads(s.read_text())
    iid = d["id"]
    app_spec = json.loads((out / "tasks/rfv2" / iid / "environment/app/spec.json").read_text())
    for k in ("q_best", "search_budget", "best_known_source"):
        if k in app_spec:
            print(f"LEAK {iid}: {k} in /app/spec.json"); bad += 1
    m1 = json.loads((out / "replay" / f"{iid}.reference.1.metrics.json").read_text())
    m2 = json.loads((out / "replay" / f"{iid}.reference.2.metrics.json").read_text())
    for m in (m1, m2):
        m.pop("grade_seconds", None); m.pop("checkerSandboxId", None)
    same = m1 == m2
    if not same or m1["reward"] != 0.0 or not m1["pass"]:
        bad += 1
    walls = [v["sim"]["wall_s_measured"] for v in m1["measured"]["corners"].values()]
    walls.append(m1["measured"]["sim"]["wall_s_measured"])
    print(f"{iid}: pass={m1['pass']} reward={m1['reward']} Q_ref={d['q_ref']:.4f} Q_best={d['q_best']:.4f} "
          f"mesh_shift={d['mesh_shift_db']:.4f} dB grade_s={m1['grade_seconds']:.1f} openEMS_walls_s={sorted(walls)} "
          f"replay_same={same}")
print("PROOF_FAIL" if bad else "PROOF_OK")
sys.exit(1 if bad else 0)
EOF
[ "$?" = 0 ] || rc=1
rm -rf "$WORK"
echo "=====HWB-EXPORT-BEGIN proof-out"
tar -czf - --exclude='*/openems/*' -C "$ROOT" proof-out | base64 -w 0; echo
echo "=====HWB-EXPORT-END"
date -u
exit $rc
