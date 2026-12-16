#!/usr/bin/env bash
# Proof run on a Docker-capable gate host (BEELINK_GATE_SANDBOX=0 beelink-gate auto ... -- tools/gate-proof.sh ...):
#   1. build the toolchain image (or pull HWBENCH_IMAGE when set) and print its id and versions
#   2. generate instances for each family inside it (reference must pass, every negative control must fail)
#   3. export them as Harbor tasks
#   4. replay, Harbor-style in fresh containers: the reference via solution/solve.sh and one negative control
#      per task, each graded by tests/test.sh exactly as the checker box runs it
#   5. print the build summaries and replay receipts as a base64 tar between markers
# usage: tools/gate-proof.sh <family:seeds>... e.g. dcdc:1-4
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
OUT="$ROOT/proof-out"
rm -rf "$OUT"; mkdir -p "$OUT"
date -u; nproc; free -g | head -2
log() { echo "[proof $(date -u +%H:%M:%S)] $*"; }

if [ -n "${HWBENCH_IMAGE:-}" ]; then
  IMG="$HWBENCH_IMAGE"; docker pull -q "$IMG" || exit 75
else
  IMG="hwbench-toolchain:proof-$$"  # per run: concurrent gates on one docker host must not share a tag
  log "building toolchain image"
  t0=$(date +%s)
  docker build --progress=plain -t "$IMG" images/toolchain > "$OUT/image-build.log" 2>&1 || { tail -80 "$OUT/image-build.log"; exit 4; }
  log "image built in $(( $(date +%s) - t0 ))s"
fi
docker image inspect ubuntu:24.04 --format "base {{index .RepoDigests 0}}" 2>/dev/null | tee "$OUT/base.txt"
docker image inspect "$IMG" --format 'image {{.Id}} size {{.Size}}' | tee "$OUT/image.txt"
docker run --rm "$IMG" cat /opt/hwbench/toolchain-versions.txt > "$OUT/toolchain-versions.txt" 2>&1
docker run --rm "$IMG" cat /opt/hwbench/manifest.tsv > "$OUT/manifest.tsv"
docker run --rm "$IMG" cat /opt/hwbench/manifest.sha256 > "$OUT/manifest.sha256"
echo "manifest $(cat "$OUT/manifest.sha256") packages $(wc -l < "$OUT/manifest.tsv") unknown-sha $(grep -c "	unknown$" "$OUT/manifest.tsv" || true)"
grep -E 'ngspice|gmsh|ELMER|Version|python ok|SMOKE' "$OUT/toolchain-versions.txt" | head -20

UIDGID="$(id -u):$(id -g)"
drun() { docker run --rm --user "$UIDGID" -e HOME=/tmp -e HWBENCH_THREADS="$(nproc)" -e PYTHONPATH=/w -v "$ROOT":/w -w /w "$IMG" "$@"; }

rc=0
for spec in "$@"; do
  fam="${spec%%:*}"; seeds="${spec#*:}"
  case "$fam" in
    dcdc) pkg=power ;;
    *) pkg="$fam" ;;
  esac
  mkdir -p "$OUT/build/$fam" "$OUT/harbor"
  log "generate $fam seeds $seeds"
  t0=$(date +%s)
  # one generator process per seed, up to HWBENCH_GEN_PAR at once (each grade already uses several threads)
  python3 - "$seeds" <<'EOF' > "$OUT/seeds-$fam.txt"
import sys
out=[]
for part in sys.argv[1].split(","):
    a,_,b=part.partition("-"); out+=range(int(a),int(b or a)+1)
print("\n".join(map(str,out)))
EOF
  xargs -P "${HWBENCH_GEN_PAR:-2}" -I{} bash -c "$(declare -f drun); IMG='$IMG' ROOT='$ROOT' UIDGID='$UIDGID'; \
    drun python3 -m hwbench.$pkg.generate --seeds {} --out /w/proof-out/build/$fam --work /tmp/gen-{} > '$OUT/build/$fam/gen-{}.log' 2>&1" \
    < "$OUT/seeds-$fam.txt"
  log "generated $fam in $(( $(date +%s) - t0 ))s"
  python3 -c '
import glob,json,sys
for f in sorted(glob.glob(sys.argv[1] + "/*/summary.json")):
    d=json.load(open(f)); n=d.get("negatives",[])
    print(d["id"], d["tier"], "ref", d["reference_pass"], "margin", round(d["reference_worst_margin"],4),
          "grade_s", d["reference_grade_s"], "neg", sum(x["rejected"] for x in n), "/", len(n), "build_s", d["build_s"])' "$OUT/build/$fam"
  for f in "$OUT"/build/$fam/gen-*.log; do grep -hE "error|Traceback|fails" "$f" | head -3; done
  drun python3 -m hwbench.$pkg.harbor_export --built /w/proof-out/build/$fam --out /w/proof-out/harbor/$fam --image "$IMG" || rc=1
done

# Harbor-style replay: fresh container from the task's environment, the agent's files, then tests/ copied in.
replay() {  # <task dir> <design source dir or "solution"> <label>
  local task="$1" src="$2" label="$3" tag cid reward
  tag="hwb-task-$$-$(basename "$task" | tr 'A-Z' 'a-z')"
  docker build -q -t "$tag" "$task/environment" > /dev/null || { echo "$label BUILD-FAIL"; return 1; }
  cid=$(docker create "$tag" sleep 3600); docker start "$cid" > /dev/null
  if [ "$src" = solution ]; then
    docker cp "$task/solution" "$cid:/solution" && docker exec "$cid" bash /solution/solve.sh
  else
    docker cp "$src/." "$cid:/app/design/"
  fi
  docker cp "$task/tests" "$cid:/tests"
  local t0=$(date +%s)
  docker exec -e CHECKER_SANDBOX_ID="gate-replay" "$cid" bash /tests/test.sh > "$OUT/replay/$label.log" 2>&1; local ec=$?
  reward=$(docker exec "$cid" cat /logs/verifier/reward.txt 2>/dev/null | tr -d '\n')
  docker cp "$cid:/logs/verifier/metrics.json" "$OUT/replay/$label.metrics.json" 2>/dev/null
  docker rm -f "$cid" > /dev/null
  echo "$label exit=$ec reward=${reward:-none} wall=$(( $(date +%s) - t0 ))s"
}
mkdir -p "$OUT/replay"
log "replay"
for task in "$OUT"/harbor/*/*/; do
  task="${task%/}"; id=$(basename "$task"); fam=$(basename "$(dirname "$task")")
  r=$(replay "$task" solution "$id.reference"); echo "$r"; [[ "$r" == *"reward=1"* ]] || rc=1
  neg=$(ls -d "$OUT/build/$fam/$id/negatives/"*/ 2>/dev/null | head -${HWBENCH_NEG_REPLAY:-1})
  for nd in $neg; do
    nd="${nd%/}"
    r=$(replay "$task" "$nd" "$id.neg.$(basename "$nd")"); echo "$r"; [[ "$r" == *"reward=0"* ]] || rc=1
  done
  # drop the task image: on a vfs-backed docker each image is a full copy of the toolchain, and the gate's
  # storage lease stops the run when a dozen of them pile up (gate drew-gtr-pro-ba7c8b8a131d0f02207c53b11ab81950)
  docker rmi -f "hwb-task-$(echo "$id" | tr 'A-Z' 'a-z')" > /dev/null 2>&1
done

# determinism: the fresh-container replay re-simulates each reference; its worst margin must equal the generator's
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

# per-run images go with the run
docker images --format '{{.Repository}}:{{.Tag}}' | grep -E "^hwb-task-$$-" | xargs -r docker rmi -f > /dev/null
[ -z "${HWBENCH_IMAGE:-}" ] && docker rmi -f "$IMG" > /dev/null
echo "=====HWB-EXPORT-BEGIN proof-out"
tar -czf - --exclude='*/sim/*' -C "$ROOT" proof-out | base64 -w 0; echo
echo "=====HWB-EXPORT-END"
date -u
exit $rc
