#!/usr/bin/env bash
# Proof of hwb-cap's Firecracker cap with local placeholder commands (no boxes): the refusals, then 6 jobs at cap 4.
# usage: tools/hwb-cap-fc-proof.sh <out-dir>
set -u
out=$1; cap=$(dirname "$0")/hwb-cap.sh
work=$(mktemp -d); export HWB_CAP_FC_CONFIG=$work/fc.conf
STATE_POOL=fcproof-$$
r() { "$cap" run "$@" >/dev/null 2>&1; echo $?; }
{
echo "missing setting: rc=$(r --pool $STATE_POOL -- bash -c true x --runtime firecracker --cpu 12 --memory 32768)"
printf '4\n%s 4\n' $STATE_POOL > $HWB_CAP_FC_CONFIG
echo "docker runtime: rc=$(r --pool $STATE_POOL -- bash -c true x --runtime docker --cpu 12 --memory 32768)"
echo "no runtime: rc=$(r --pool $STATE_POOL -- bash -c true x --cpu 12 --memory 32768)"
echo "cpu 16: rc=$(r --pool $STATE_POOL -- bash -c true x --runtime firecracker --cpu 16 --memory 32768)"
echo "memory 65536: rc=$(r --pool $STATE_POOL -- bash -c true x --runtime firecracker --cpu 12 --memory 65536)"
echo "no memory: rc=$(r --pool $STATE_POOL -- bash -c true x --runtime firecracker --cpu 12)"
printf '5\n%s 5\n' $STATE_POOL > $HWB_CAP_FC_CONFIG
echo "total 5 past FC_CEILING 4: rc=$(r --pool $STATE_POOL -- bash -c true x --runtime firecracker --cpu 12 --memory 32768)"
printf '4\n%s 4\n' $STATE_POOL > $HWB_CAP_FC_CONFIG
for i in 1 2 3 4 5 6; do
  ( "$cap" run --pool $STATE_POOL --label job$i -- bash -c 'echo "start $(date +%s.%N) $0"; sleep 4; echo "end $(date +%s.%N) $0"' job$i --runtime firecracker --cpu 12 --memory 32768 >> $work/runs.log 2>/dev/null ) &
done
peak=0
for t in $(seq 1 60); do n=$("$cap" live | grep -c "$STATE_POOL/"); (( n > peak )) && peak=$n; sleep 0.25; done
wait
echo "6 jobs at cap 4: peak held slots by hwb-cap live = $peak"
python3 -I - $work/runs.log <<'PY'
import sys
ev=[]
for l in open(sys.argv[1]):
    k,t,j=l.split(); ev.append((float(t), 1 if k=="start" else -1, j))
ev.sort(); cur=peak=0
for t,d,j in ev: cur+=d; peak=max(peak,cur)
print(f"jobs run {sum(1 for e in ev if e[1]==1)}, peak concurrent by start/end times = {peak}")
print("PASS" if peak==4 and sum(1 for e in ev if e[1]==1)==6 else "FAIL")
PY
} | tee "$out/result.txt"
rm -rf /home/drew/.local/state/hwb-cap/slots/$STATE_POOL "$work"
