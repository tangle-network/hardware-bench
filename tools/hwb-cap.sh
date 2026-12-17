#!/usr/bin/env bash
# hwb-cap: the one gate every hardware-bench launcher passes before it creates a Tangle Sandbox box.
#
# Why: on 17 Dec 13 x 12-CPU toolchain boxes plus the board's loops saturated us1's three Docker hosts and rolled back
# a release. Until the toolchain image runs on Firecracker, hardware boxes are capped, total, across the board, v2
# searches and proofs on this host (every hardware launcher runs on drew-gtr-pro). A slot is one Sandbox box, not one
# cell: a board cell on the agent-runtime graph setup holds 2 boxes (board-graph beside board-agent), so its launcher
# asks for --boxes 2 (lead 2e060ec9, 17 Dec).
#
# usage: hwb-cap run --pool P [--boxes N] [--label L] -- <command...>
#                                                    run <command> holding N slots of pool P (default 1), all or none
#        hwb-cap live                                      list the slots held now
#
# The cap is a required setting in $CONFIG:
#   line 1: the total, an integer 1..CEILING
#   then one line per pool, "<pool> <slots>", e.g. "board 2" and "search 1"; the pools may not sum past the total
# A missing setting, a total out of range, a pool that isn't listed or has 0 slots, or pools summing past the total
# refuses the launch (exit 78) before <command> starts, so no box is created. CEILING is fixed here, so the setting
# can only lower the cap. Slots are flock(1) locks on <state>/slots/<pool>/<n>; a slot frees when its holder exits,
# crash included, because the kernel drops the lock with the process.
#
# Firecracker pools (a name starting "fc") are a separate cap with its own setting, $FC_CONFIG, in the same format, and
# its own ceiling FC_CEILING, counted apart from the Docker cap. Lead 7c12f755 (17 Dec): 4 boxes of up to 12 vCPU / 32 GB,
# 48 vCPU in all, once a 12-vCPU box booted through `sandbox run` and delivered at least 90% of its CPUs. A command run
# under an fc pool must pass `--runtime firecracker`, `--cpu N` with N <= FC_MAX_CPU and `--memory M` with
# M <= FC_MAX_MEM, or it is refused, so an fc slot can never launch a Docker box or a larger one. Firecracker jobs go
# through tools/hwb-fc-run.sh, which adds the per-box brake (70% host CPU).
#
# Hold: while <state>/hold/<pool> exists, waiters in that pool wait instead of acquiring; running holders are untouched.
# tools/board-brake.sh sets the board hold while one of our board boxes sits on a host above 70% CPU (lead 0fbe4522,
# 17 Dec: the Docker board runs under the running brake), so no new board box starts on a hot host.
set -euo pipefail

CEILING=3
STATE=/home/drew/.local/state/hwb-cap
CONFIG="${HWB_CAP_CONFIG:-$STATE/max-concurrent}"   # the path may move (the refusal proof uses it); CEILING may not
FC_CEILING=4
FC_MAX_CPU=12
FC_MAX_MEM=32768
FC_CONFIG="${HWB_CAP_FC_CONFIG:-$STATE/max-concurrent-firecracker}"

refuse() { echo "hwb-cap: refused: $*" >&2; exit 78; }

read_cap() {  # <pool> -> that pool's slot count, after checking the whole setting
  if [[ "$1" == fc* ]]; then CONFIG=$FC_CONFIG CEILING=$FC_CEILING; fi
  [ -f "$CONFIG" ] || refuse "no cap setting at $CONFIG (line 1: a total 1..$CEILING; then '<pool> <slots>' lines)"
  local total; total=$(head -n1 "$CONFIG" | tr -d '[:space:]')
  [[ "$total" =~ ^[0-9]+$ ]] || refuse "cap total '$total' at $CONFIG is not an integer"
  (( total >= 1 && total <= CEILING )) || refuse "cap total $total at $CONFIG is outside 1..$CEILING"
  local sum=0 want="" name n
  while read -r name n; do
    [ -n "$name" ] || continue
    [[ "$n" =~ ^[0-9]+$ ]] || refuse "pool '$name' at $CONFIG has no slot count"
    sum=$((sum + n))
    if [ "$name" = "$1" ]; then want=$n; fi
  done < <(tail -n +2 "$CONFIG")
  (( sum <= total )) || refuse "pools at $CONFIG sum to $sum slots, past the total $total"
  [ -n "$want" ] || refuse "pool '$1' is not in $CONFIG"
  (( want >= 1 )) || refuse "pool '$1' has 0 slots"
  echo "$want"
}

cmd=${1:-}; shift || true
case "$cmd" in
  live)
    mkdir -p "$STATE/slots"
    for f in "$STATE"/slots/*/*; do
      [ -e "$f" ] || continue
      if ! flock -n "$f" true 2>/dev/null; then echo "${f#"$STATE"/slots/} $(cat "$f" 2>/dev/null)"; fi
    done
    ;;
  run)
    label="" pool="" boxes=1
    while :; do
      case "${1:-}" in
        --pool) pool=${2:-}; shift 2 ;;
        --boxes) boxes=${2:-}; shift 2 ;;
        --label) label=${2:-}; shift 2 ;;
        *) break ;;
      esac
    done
    [[ "$pool" =~ ^[a-z][a-z0-9-]*$ ]] || refuse "--pool <name> is required"
    [ "${1:-}" = "--" ] && shift
    [ $# -gt 0 ] || refuse "no command given"
    [[ "$boxes" =~ ^[1-9][0-9]*$ ]] || refuse "--boxes must be a positive integer"
    if [[ "$pool" == fc* ]]; then  # the command itself must ask for a small Firecracker box
      rt="" cpu="" mem=""
      for ((i = 1; i < $#; i++)); do
        j=$((i + 1))
        case "${!i}" in --runtime) rt=${!j} ;; --cpu) cpu=${!j} ;; --memory) mem=${!j} ;; esac
      done
      [ "$rt" = firecracker ] || refuse "pool '$pool' runs only commands that pass --runtime firecracker"
      [[ "$cpu" =~ ^[0-9]+$ ]] && (( cpu >= 1 && cpu <= FC_MAX_CPU )) || refuse "pool '$pool' runs only commands with --cpu 1..$FC_MAX_CPU"
      [[ "$mem" =~ ^[0-9]+$ ]] && (( mem >= 1 && mem <= FC_MAX_MEM )) || refuse "pool '$pool' runs only commands with --memory 1..$FC_MAX_MEM"
    fi
    cap=$(read_cap "$pool")
    (( boxes <= cap )) || refuse "--boxes $boxes is more than pool '$pool' has ($cap)"
    mkdir -p "$STATE/slots/$pool"
    while :; do
      if [ -e "$STATE/hold/$pool" ]; then sleep 15; continue; fi
      # take free slots until we hold $boxes; with fewer, release them all and wait, so two multi-box waiters can't
      # each hold part of the pool and starve each other
      held=() fds=()
      for ((n = 0; n < cap && ${#held[@]} < boxes; n++)); do
        slot="$STATE/slots/$pool/$n"
        exec {fd}>>"$slot"
        if flock -n "$fd"; then held+=("$n"); fds+=("$fd"); else exec {fd}>&-; fi
      done
      if (( ${#held[@]} == boxes )); then
        for n in "${held[@]}"; do
          printf '%s pid=%s since=%s label=%s boxes=%s\n' "$(hostname)" "$$" "$(date -u +%FT%TZ)" "${label:-$1}" "$boxes" > "$STATE/slots/$pool/$n"
        done
        echo "hwb-cap: $pool slots ${held[*]} ($boxes of $cap) acquired at $(date -u +%FT%TZ) for ${label:-$1}" >&2
        set +e; "$@"; rc=$?; set -e
        for n in "${held[@]}"; do : > "$STATE/slots/$pool/$n"; done
        echo "hwb-cap: $pool slots ${held[*]} released at $(date -u +%FT%TZ) rc=$rc" >&2
        exit "$rc"
      fi
      for fd in "${fds[@]}"; do exec {fd}>&-; done
      sleep 5
    done
    ;;
  *) refuse "usage: hwb-cap run --pool P [--boxes N] [--label L] -- <command...> | hwb-cap live" ;;
esac
