#!/usr/bin/env bash
# hwb-cap: the one gate every hardware-bench launcher passes before it creates a Tangle Sandbox box.
#
# Why: on 17 Dec 13 x 12-CPU toolchain boxes plus the board's loops saturated us1's three Docker hosts and rolled back
# a release. Until the toolchain image runs on Firecracker, hardware boxes are capped at 3 live at once, total, across
# the board, v2 searches and proofs on this host (every hardware launcher runs on drew-gtr-pro).
#
# usage: hwb-cap run --pool P [--label L] -- <command...>   run <command> holding one slot of pool P (waits for one)
#        hwb-cap live                                      list the slots held now
#
# The cap is a required setting in $CONFIG:
#   line 1: the total, an integer 1..CEILING
#   then one line per pool, "<pool> <slots>", e.g. "board 2" and "search 1"; the pools may not sum past the total
# A missing setting, a total out of range, a pool that isn't listed or has 0 slots, or pools summing past the total
# refuses the launch (exit 78) before <command> starts, so no box is created. CEILING is fixed here, so the setting
# can only lower the cap. Slots are flock(1) locks on <state>/slots/<pool>/<n>; a slot frees when its holder exits,
# crash included, because the kernel drops the lock with the process.
set -euo pipefail

CEILING=3
STATE=/home/drew/.local/state/hwb-cap
CONFIG="${HWB_CAP_CONFIG:-$STATE/max-concurrent}"   # the path may move (the refusal proof uses it); CEILING may not

refuse() { echo "hwb-cap: refused: $*" >&2; exit 78; }

read_cap() {  # <pool> -> that pool's slot count, after checking the whole setting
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
    label="" pool=""
    while :; do
      case "${1:-}" in
        --pool) pool=${2:-}; shift 2 ;;
        --label) label=${2:-}; shift 2 ;;
        *) break ;;
      esac
    done
    [[ "$pool" =~ ^[a-z][a-z0-9-]*$ ]] || refuse "--pool <name> is required"
    [ "${1:-}" = "--" ] && shift
    [ $# -gt 0 ] || refuse "no command given"
    cap=$(read_cap "$pool")
    mkdir -p "$STATE/slots/$pool"
    while :; do
      for ((n = 0; n < cap; n++)); do
        slot="$STATE/slots/$pool/$n"
        exec {fd}>>"$slot"
        if flock -n "$fd"; then
          printf '%s pid=%s since=%s label=%s\n' "$(hostname)" "$$" "$(date -u +%FT%TZ)" "${label:-$1}" > "$slot"
          echo "hwb-cap: $pool slot $n of $cap acquired at $(date -u +%FT%TZ) for ${label:-$1}" >&2
          set +e; "$@"; rc=$?; set -e
          : > "$slot"
          echo "hwb-cap: $pool slot $n released at $(date -u +%FT%TZ) rc=$rc" >&2
          exit "$rc"
        fi
        exec {fd}>&-
      done
      sleep 5
    done
    ;;
  *) refuse "usage: hwb-cap run --pool P [--label L] -- <command...> | hwb-cap live" ;;
esac
