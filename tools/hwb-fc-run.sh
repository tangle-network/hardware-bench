#!/usr/bin/env bash
# hwb-fc-run: run one hardware job on a Firecracker box, with the per-box brake (lead 7c12f755, 17 Dec).
#
# Run it under the Firecracker cap, which checks the --runtime/--cpu/--memory flags given here:
#   hwb-cap run --pool fc --label L -- tools/hwb-fc-run.sh --name hwb-x --archive a.tgz --runtime firecracker \
#       --cpu 12 --memory 32768 --timeout 3h --env <digest> -- <command...>
#
# Brake: once the job's box exists, look up its host and that host's CPU (tangle-ops orchestrators capacity). Above
# BRAKE_PCT (70) the job is cancelled (killing the `sandbox run` client cancels it) and retried; an unknown host counts
# as a bad placement too. Two bad placements in a row stop the launcher with exit 75 and nothing running. Every
# placement is logged as an HWB-PLACE line: time, attempt, job, box, host, host CPU, verdict.
# The check at placement can't see the box's own coming load (17 Dec 07:10Z: two boxes passed ovh-02 at 47.8% and took it
# to 99.9% within a minute), so while the job runs the host's CPU is re-read every WATCH_S seconds (HWB-WATCH lines).
# Above BRAKE_PCT, or with the host unreadable 3 times in a row, the job is cancelled and the launcher exits 76; a search
# resumes from its last checkpoint. A create that fails retryably before any box exists (image still being prepared on
# the host, network error) waits 90 s and retries, up to MAX_TRANSIENT times, without counting as a bad placement.
# OMP_NUM_THREADS is set to --cpu per job: the image sets 4 (wave-1 contract), and nproc and OpenMP both obey it,
# so without this a 12-vCPU box would size everything to 4 threads (image-builds, 17 Dec).
set -u
BRAKE_PCT=70
# HWB_BRAKE_PCT may lower the threshold (the brake proof forces bad placements with it); it can never raise it
if [[ ${HWB_BRAKE_PCT:-} =~ ^[0-9]+$ ]] && (( HWB_BRAKE_PCT < BRAKE_PCT )); then BRAKE_PCT=$HWB_BRAKE_PCT; fi
WATCH_PCT=$BRAKE_PCT  # HWB_WATCH_PCT lowers only the running check (its proof); never above BRAKE_PCT
if [[ ${HWB_WATCH_PCT:-} =~ ^[0-9]+$ ]] && (( HWB_WATCH_PCT < WATCH_PCT )); then WATCH_PCT=$HWB_WATCH_PCT; fi
MAX_BAD=2
MAX_TRANSIENT=8
WATCH_S=60
name="" archive="" runtime="" cpu="" mem="" timeout="" env="" profile=braid-prod
while [ $# -gt 0 ]; do
  case "$1" in
    --name) name=$2; shift 2 ;;
    --archive) archive=$2; shift 2 ;;
    --runtime) runtime=$2; shift 2 ;;
    --cpu) cpu=$2; shift 2 ;;
    --memory) mem=$2; shift 2 ;;
    --timeout) timeout=$2; shift 2 ;;
    --env) env=$2; shift 2 ;;
    --profile) profile=$2; shift 2 ;;  # the credential decides the cell (us1 or eu1); only lead-approved names pass
    --) shift; break ;;
    *) echo "hwb-fc-run: unknown option $1" >&2; exit 64 ;;
  esac
done
[ "$runtime" = firecracker ] || { echo "hwb-fc-run: --runtime firecracker is required" >&2; exit 64; }
[[ $name =~ ^hwb- ]] || { echo "hwb-fc-run: --name must start with hwb-" >&2; exit 64; }
[[ $env =~ ^ghcr\.io/tangle-network/hardware-bench-toolchain@sha256:[0-9a-f]{64}$ ]] || { echo "hwb-fc-run: --env must be a pinned toolchain digest" >&2; exit 64; }
[ -f "$archive" ] && [ $# -gt 0 ] || { echo "hwb-fc-run: --archive file and a command are required" >&2; exit 64; }
APPROVED_PROFILES=$(cat /home/drew/.local/state/hwb-cap/approved-profiles 2>/dev/null || echo braid-prod)
grep -qxF "$profile" <<< "$APPROVED_PROFILES" || { echo "hwb-fc-run: profile '$profile' is not in ~/.local/state/hwb-cap/approved-profiles" >&2; exit 64; }
T=(env TANGLE_PROFILE="$profile" tangle)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

host_cpu() {  # <host> -> its cpu% from the capacity table, or nothing
  timeout 60 tangle-ops orchestrators capacity 2>/dev/null | awk -v h="$1" '$1 == h { print $3; exit }'
}

bad=0 attempt=0 transient=0
while :; do
  attempt=$((attempt + 1))
  log=$work/run-$attempt.log
  "${T[@]}" sandbox run --archive "$archive" --environment "$env" --runtime firecracker --cpu "$cpu" --memory "$mem" \
    --timeout "$timeout" --name "$name" -e OMP_NUM_THREADS="$cpu" -- "$@" > >(tee "$log") 2>&1 &
  client=$!
  job="" box="" host="" url="" pct="" verdict=""
  for _ in $(seq 1 120); do  # up to 20 min for the box to exist (image builds can take that long on a new host)
    kill -0 "$client" 2>/dev/null || break
    [ -n "$job" ] || job=$(grep -oE "job_[a-z0-9]{24}" "$log" | head -1)
    if [ -n "$job" ]; then
      box=$("${T[@]}" sandbox job "$job" --json 2>/dev/null | python3 -I -c 'import json,sys; d=json.load(sys.stdin); d=d.get("job",d); print(d.get("sandboxId") or "")' 2>/dev/null)
      if [ -n "$box" ]; then
        url=$("${T[@]}" sandbox get "$box" --json 2>/dev/null | python3 -I -c 'import json,sys; d=json.load(sys.stdin); d=d.get("sandbox",d); print((d.get("connection") or {}).get("hostUrl") or "")' 2>/dev/null)
        # us1 hosts are us1-ovh-NN; eu1 hosts are production-host-agent-NN in the capacity table (the router places our
        # creates in either cell). Any other URL leaves host empty, which counts as a bad placement (fail closed).
        if [[ $url =~ ^https://([0-9]+)\.h\.us1\.tangle\.sh ]]; then host="us1-ovh-${BASH_REMATCH[1]}"; break
        elif [[ $url =~ ^https://([0-9]+)\.h\.eu1\.tangle\.sh ]]; then host="production-host-agent-${BASH_REMATCH[1]}"; break
        elif [ -n "$url" ]; then break; fi
      fi
    fi
    sleep 10
  done
  if ! kill -0 "$client" 2>/dev/null; then  # the job ended before we placed it (fast job, or a create error)
    wait "$client"; rc=$?
    if [ -z "$box" ] && grep -qE "FIRECRACKER_IMAGE_BUILDING|NETWORK_ERROR" "$log" && [ "$transient" -lt "$MAX_TRANSIENT" ]; then
      transient=$((transient + 1))
      echo "HWB-PLACE $(date -u +%FT%TZ) attempt=$attempt job=${job:-none} box=none host=unknown cpu=- verdict=retry-transient n=$transient" >&2
      sleep 90; continue
    fi
    echo "HWB-PLACE $(date -u +%FT%TZ) attempt=$attempt job=${job:-none} box=${box:-none} host=${host:-unknown} cpu=- verdict=ended-before-check rc=$rc" >&2
    exit "$rc"
  fi
  [ -n "$host" ] && pct=$(host_cpu "$host")
  if [ -z "$host" ] || [ -z "$pct" ]; then verdict=bad-unknown-host
  elif awk -v p="$pct" -v b="$BRAKE_PCT" 'BEGIN { exit !(p > b) }'; then verdict=bad-hot-host
  else verdict=ok
  fi
  echo "HWB-PLACE $(date -u +%FT%TZ) attempt=$attempt job=${job:-none} box=${box:-none} host=${host:-unknown} url=${url:-none} cpu=${pct:--} verdict=$verdict" >&2
  if [ "$verdict" = ok ]; then
    unknown=0
    while kill -0 "$client" 2>/dev/null; do
      for _ in $(seq 1 "$WATCH_S"); do kill -0 "$client" 2>/dev/null || break; sleep 1; done
      kill -0 "$client" 2>/dev/null || break
      pct=$(host_cpu "$host")
      if [ -z "$pct" ]; then unknown=$((unknown + 1)); else unknown=0; fi
      echo "HWB-WATCH $(date -u +%FT%TZ) job=$job host=$host cpu=${pct:--}" >&2
      if [ "$unknown" -ge 3 ] || { [ -n "$pct" ] && awk -v p="$pct" -v b="$WATCH_PCT" 'BEGIN { exit !(p > b) }'; }; then
        echo "HWB-BRAKE $(date -u +%FT%TZ) job=$job box=$box host=$host cpu=${pct:-unreadable} limit=$WATCH_PCT: cancelling" >&2
        kill -INT "$client" 2>/dev/null; sleep 5; kill "$client" 2>/dev/null; wait "$client" 2>/dev/null
        exit 76
      fi
    done
    wait "$client"; exit $?
  fi
  kill -INT "$client" 2>/dev/null; sleep 5; kill "$client" 2>/dev/null; wait "$client" 2>/dev/null
  bad=$((bad + 1))
  if [ "$bad" -ge "$MAX_BAD" ]; then
    echo "HWB-PLACE $(date -u +%FT%TZ) stop: $bad bad placements in a row" >&2
    exit 75
  fi
  sleep 30
done
