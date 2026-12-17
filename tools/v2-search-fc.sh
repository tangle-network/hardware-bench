#!/usr/bin/env bash
# v2 best-known NSGA-II searches on Firecracker, one box at a time (lead 297815db, 17 Dec), through hwb-cap --pool fc and
# tools/hwb-fc-run.sh, which brakes at placement and re-reads the host's CPU every 60 s while the box runs (exit 76 when
# it cancels a box above 70%).
#
# usage: tools/v2-search-fc.sh <image digest> <base tree.tgz> <out dir> <resume dir> <instance>...
#   Instances run in the order given. Each one resumes from the newest log holding an HWB-CKPT line: its own earlier
#   attempt in <out dir> first, else <resume dir>/<instance>.log, else it starts fresh.
#   After 2 brake trips at 12 vCPU, every later box is 6 vCPU / 16 GB with 6 workers (lead: "drop that box to 6 vCPU").
#   A box the brake cancels is retried from its checkpoint after 10 min; 4 trips on one instance stop the whole run.
#   Preempt for the Arena data engine (it has priority) by stopping this script between boxes: the search resumes later.
set -uo pipefail
IMG=$1 base=$2 out=$3 resume=$4; shift 4
[[ $IMG =~ ^ghcr\.io/tangle-network/hardware-bench-toolchain@sha256:[0-9a-f]{64}$ ]] || { echo "bad image digest" >&2; exit 9; }
command -v hwb-cap >/dev/null || { echo "hwb-cap missing: refusing before any create" >&2; exit 78; }
cd /home/drew/lanes/hardware-bench
mkdir -p "$out"
trips_total=${HWB_START_TRIPS:-0}  # 2 starts at 6 vCPU (17 Dec 07:19Z: one 12-vCPU box alone took us1-ovh-02 to 99.9%)
for t in "$@"; do
  trips=0 n=0
  while :; do
    n=$((n + 1))
    if [ "$trips_total" -ge 2 ]; then cpu=6 mem=16384; else cpu=12 mem=32768; fi
    prev=""
    for cand in $(ls -t "$out/$t".*.log 2>/dev/null) "$resume/$t.log"; do
      if [ -s "$cand" ] && grep -q "^HWB-CKPT " "$cand"; then prev=$cand; break; fi
    done
    tree=$out/$t.tgz res=""
    if [ -n "$prev" ]; then
      stage=$(mktemp -d); tar -xzf "$base" -C "$stage"; cp "$prev" "$stage/resume.log"
      tar -czf "$tree" -C "$stage" . && rm -rf "$stage"; res="--resume resume.log"
    else
      cp "$base" "$tree"
    fi
    log=$out/$t.$(date -u +%Y%m%dT%H%M%SZ).log
    echo "== $(date -u +%FT%TZ) $t attempt $n cpu=$cpu resume=${prev:-none}" | tee -a "$out/driver.log"
    hwb-cap run --pool fc --label "nsga-$t" -- tools/hwb-fc-run.sh --name "hwb-nsga-$t" --archive "$tree" \
      --runtime firecracker --cpu "$cpu" --memory "$mem" --timeout 3h --env "$IMG" -- \
      bash -c "export PATH=/usr/local/bin:/usr/bin:/bin; echo nproc=\$(nproc) online=\$(cat /sys/devices/system/cpu/online) ngspice=\$(ngspice -v 2>&1 | grep -oE 'ngspice-[0-9]+' | head -1); \
        python3 research/prototype/search.py --instance pilot/$t/instance.json --reference pilot/$t/reference \
        --out out --pop 100 --evaluations 20000 --workers $cpu --max-hours 2 $res" \
      > "$log" 2>&1
    rc=$?
    echo "exit=$rc" >> "$log"
    echo "== $(date -u +%FT%TZ) $t attempt $n rc=$rc" | tee -a "$out/driver.log"
    if [ "$rc" -eq 76 ]; then
      trips=$((trips + 1)); trips_total=$((trips_total + 1))
      [ "$trips" -ge 4 ] && { echo "stop: $t braked $trips times" | tee -a "$out/driver.log"; exit 76; }
      sleep 600; continue
    fi
    [ "$rc" -eq 75 ] && { echo "stop: placement refused twice for $t" | tee -a "$out/driver.log"; exit 75; }
    [ "$rc" -eq 0 ] || { echo "stop: $t ended rc=$rc (create or search error)" | tee -a "$out/driver.log"; exit "$rc"; }
    break  # done; move to the next instance
  done
done
