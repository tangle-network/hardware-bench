#!/usr/bin/env bash
# Proof for hwb-cap: (1) with the cap setting removed a launch refuses before any create; (2) four real Sandbox jobs
# launched at once with the cap at 3 never have more than 3 live. Each job is a 1-CPU box on the default environment
# (no toolchain image, no us1 Docker load to speak of) that prints its own start and end time.
set -uo pipefail
out=${1:?usage: hwb-cap-proof.sh <out dir>}; mkdir -p "$out"
job() {  # $1 label
  TANGLE_PROFILE=braid-prod tangle sandbox run --archive "$out/empty.tgz" --runtime firecracker --cpu 1 --memory 1024 --timeout 10m \
    --name "hwb-capproof-$1" -- bash -c 'echo "INBOX start $(date +%s.%N)"; sleep 45; echo "INBOX end $(date +%s.%N)"'
}
export -f job; export out
mkdir -p "$out/empty" && tar -czf "$out/empty.tgz" -C "$out/empty" .

echo "== 1. cap setting removed"
HWB_CAP_CONFIG="$out/no-such-setting" hwb-cap run --pool proof --label refusal -- bash -c 'echo CREATE-REACHED; job refusal' > "$out/refusal.log" 2>&1
echo "exit=$?" >> "$out/refusal.log"; cat "$out/refusal.log"
grep -q CREATE-REACHED "$out/refusal.log" && { echo "FAIL: the command ran"; exit 1; }

printf "3\nproof 3\n" > "$out/cap-3.conf"; export HWB_CAP_CONFIG="$out/cap-3.conf"
echo "== 2. four jobs at cap 3 (pool proof)"
( while :; do echo "$(date +%s) $(hwb-cap live | wc -l)"; sleep 1; done ) > "$out/live-samples.txt" &
sampler=$!
for i in 1 2 3 4; do hwb-cap run --pool proof --label "capproof-$i" -- bash -c "job $i" > "$out/job-$i.log" 2>&1 & sleep 0.2; done
wait $(jobs -p | grep -v "^$sampler$")
kill $sampler
python3 -I - "$out" <<'PY'
import sys, re, glob
out = sys.argv[1]
iv = []
for f in sorted(glob.glob(out + "/job-*.log")):
    t = open(f).read()
    s = re.search(r"INBOX start ([0-9.]+)", t); e = re.search(r"INBOX end ([0-9.]+)", t)
    acq = re.search(r"slot (\d+) of (\d+) acquired at (\S+)", t)
    print(f.split("/")[-1], "slot", acq.group(1) if acq else None, "start", s and s.group(1), "end", e and e.group(1))
    if s and e: iv.append((float(s.group(1)), float(e.group(1))))
events = sorted([(a, 1) for a, b in iv] + [(b, -1) for a, b in iv], key=lambda x: (x[0], x[1]))
live = peak = 0
for _, d in events:
    live += d; peak = max(peak, live)
samples = [int(l.split()[1]) for l in open(out + "/live-samples.txt") if l.strip()]
print(f"jobs completed {len(iv)} of 4; peak boxes live at once (in-box clocks) {peak}; peak slots held (1 s samples) {max(samples)}")
sys.exit(0 if len(iv) == 4 and peak <= 3 and max(samples) <= 3 else 1)
PY
