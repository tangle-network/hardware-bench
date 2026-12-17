#!/usr/bin/env bash
# Proof of the v2 power family inside the pinned toolchain image (run by the parent lane via tools/hwb-runs.sh
# powerv2-proof, which creates a fresh hwb- Tangle Sandbox from the pinned digest under hwb-cap).
#   1. refuse unless the box is the pinned image and ngspice is the image's (/usr/bin)
#   2. generate powerv2 instances (reference feasible with gap 0; every negative control scores 0)
#   3. export Harbor tasks and check /app/spec.json leaks no hidden best-known or Monte Carlo seed
#   4. replay each task from scratch as the checker box does: reference via solution/solve.sh (reward 0, feasible),
#      a second from-scratch reference grade (bit-identical metrics.json), and every negative control (reward 0)
#   5. report grade wall times, Monte Carlo yield, and print proof-out as a base64 tar between HWB-EXPORT markers
# usage (from repo root): bash tools/powerv2-proof.sh [seeds, default 1-4]
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
SEEDS="${1:-1-4}"
IMAGE=ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3
PIN=715ce9c174d1ce3296f272d22d57af3c0afe6e0f2d446aac3cb360438cf2a34b
OUT="$ROOT/proof-out"
rm -rf "$OUT"; mkdir -p "$OUT/replay"
log() { echo "[powerv2-proof $(date -u +%H:%M:%S)] $*"; }
date -u; nproc
[ -f /opt/hwbench/manifest.sha256 ] || { log "refusing: not the pinned image (no /opt/hwbench/manifest.sha256)"; exit 2; }
[ "$(cat /opt/hwbench/manifest.sha256)" = "$PIN" ] || { log "refusing: package manifest is not the pinned image's"; exit 2; }
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
case "$(command -v ngspice)" in /usr/bin/*|/usr/local/bin/*) ;; *) log "refusing: ngspice is not the image's"; exit 2 ;; esac
cp /opt/hwbench/manifest.tsv /opt/hwbench/manifest.sha256 "$OUT/"
{ git rev-parse HEAD 2>/dev/null || true; ngspice -v 2>&1 | head -3; } > "$OUT/toolchain.txt"
export PYTHONPATH="$ROOT" HWBENCH_THREADS="$(nproc)"
WORK="${TMPDIR:-/tmp}/hwb-powerv2-proof-$$"; mkdir -p "$WORK"

log "generate powerv2 seeds $SEEDS"
rc=0
python3 - "$SEEDS" <<'EOF' | xargs -P "${HWBENCH_GEN_PAR:-2}" -I{} bash -c \
  "python3 -m hwbench.powerv2.generate --seeds {} --out '$OUT/build/powerv2' --work '$WORK/gen-{}' > '$OUT/build/gen-{}.log' 2>&1 || echo 'seed {} FAILED'"
import sys
for part in sys.argv[1].split(","):
    a, _, b = part.partition("-")
    print("\n".join(map(str, range(int(a), int(b or a) + 1))))
EOF
for f in "$OUT"/build/gen-*.log; do
  grep -hE 'Traceback|no reference found' "$f" | head -5 && rc=1
done
compgen -G "$OUT/build/powerv2/*/summary.json" > /dev/null || { log "no instances generated"; exit 2; }

python3 -m hwbench.powerv2.harbor_export --built "$OUT/build/powerv2" --out "$OUT/tasks/powerv2" --image "$IMAGE" || rc=1

if [ "$(id -u)" = 0 ]; then B=""; else B="$OUT/box"; fi
rebase() { sed -e "s#/tests#$B/tests#g" -e "s#/logs#$B/logs#g" -e "s#/app#$B/app#g" "$1" > "$2"; }
replay() {  # <task dir> <design dir or "solution"> <label>
  local task="$1" src="$2" label="$3" t0 ec reward
  rm -rf "$B/app" "$B/tests" "$B/logs" "$B/solution"; mkdir -p "$B/app/design" "$B/logs"
  cp -r "$task/environment/app/." "$B/app/"
  if [ "$src" = solution ]; then
    cp -r "$task/solution" "$B/solution"; rebase "$task/solution/solve.sh" "$B/solution/solve.sh"; bash "$B/solution/solve.sh"
  else cp -r "$src/." "$B/app/design/"; fi
  cp -r "$task/tests" "$B/tests"; rebase "$task/tests/test.sh" "$B/tests/test.sh"
  t0=$(date +%s)
  (cd / && CHECKER_SANDBOX_ID="${CHECKER_SANDBOX_ID:-powerv2-proof}" bash "$B/tests/test.sh") > "$OUT/replay/$label.log" 2>&1; ec=$?
  reward=$(tr -d '\n' < "$B/logs/verifier/reward.txt" 2>/dev/null)
  cp "$B/logs/verifier/metrics.json" "$OUT/replay/$label.metrics.json" 2>/dev/null
  echo "$label exit=$ec reward=${reward:-none} wall=$(( $(date +%s) - t0 ))s"
  rm -rf "$B/app" "$B/tests" "$B/logs" "$B/solution"
}

log "Harbor-style replay"
for task in "$OUT"/tasks/powerv2/*/; do
  task="${task%/}"; id=$(basename "$task")
  r=$(replay "$task" solution "$id.reference.1"); echo "$r"
  [[ "$r" == *"exit=0 reward=0.000000000"* ]] || rc=1
  r2=$(replay "$task" solution "$id.reference.2"); echo "$r2"
  [[ "$r2" == *"exit=0 reward=0.000000000"* ]] || rc=1
  for nd in "$OUT/build/powerv2/$id/negatives"/*/; do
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
for s in sorted(out.glob("build/powerv2/*/summary.json")):
    d = json.loads(s.read_text())
    iid = d["id"]
    app_spec = json.loads((out / "tasks/powerv2" / iid / "environment/app/spec.json").read_text())
    for k in ("q_best", "q_ref", "mc_seed", "search_budget"):
        if k in app_spec:
            print(f"LEAK {iid}: {k} in /app/spec.json"); bad += 1
    instr = (out / "tasks/powerv2" / iid / "instruction.md").read_text()
    if f"{d['reference_point'][0]:.6g}" not in instr or f"{d['reference_point'][2]:.6f}" not in instr:
        print(f"INSTRUCTION {iid}: reference point numbers missing"); bad += 1
    m1 = json.loads((out / "replay" / f"{iid}.reference.1.metrics.json").read_text())
    m2 = json.loads((out / "replay" / f"{iid}.reference.2.metrics.json").read_text())
    for m in (m1, m2):
        m.pop("grade_seconds", None); m.pop("checkerSandboxId", None)
    same = m1 == m2
    gen_same = m1["worst_margin"] == d["reference_worst_margin"]
    if not same or not gen_same or m1["reward"] != 0.0 or not m1["pass"]:
        bad += 1
    print(f"{iid}: pass={m1['pass']} reward={m1['reward']} Q_ref={d['q_ref']:.6g} Q_best={d['q_best']:.6g} "
          f"mc_yield={m1['feasibility']['mc_yield']} grade_s={m1['grade_seconds']:.1f} "
          f"replay_same={same} generator_same={gen_same}")
print("PROOF_FAIL" if bad else "PROOF_OK")
sys.exit(1 if bad else 0)
EOF
[ "$?" = 0 ] || rc=1
rm -rf "$WORK"
echo "=====HWB-EXPORT-BEGIN proof-out"
tar -czf - --exclude='*/sim/*' -C "$ROOT" proof-out | base64 -w 0; echo
echo "=====HWB-EXPORT-END"
date -u
exit $rc
