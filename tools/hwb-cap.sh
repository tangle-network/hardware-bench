#!/usr/bin/env bash
# hwb-cap: the one gate every hardware-bench launcher passes before it creates a Tangle Sandbox box.
#
# Why: on 17 Dec 13 x 12-CPU toolchain boxes plus the board's loops saturated us1's three Docker hosts and rolled back
# a release. Until the toolchain image runs on Firecracker, hardware boxes are capped at 3 live at once, total, across
# the board, v2 searches and proofs on this host (every hardware launcher runs on drew-gtr-pro).
#
# usage: hwb-cap run [--label L] -- <command...>   run <command> while holding one slot (waits for a free one)
#        hwb-cap live                              list the slots held now
#
# The cap is a required setting: the first line of $CONFIG, an integer 1..CEILING. A missing, empty or
# out-of-range setting refuses the launch (exit 78) before <command> starts, so no box is created. CEILING is fixed
# here, so the setting can only lower the cap. Slots are flock(1) locks on <state>/slots/<n>; a slot frees when its
# holder exits, crash included, because the kernel drops the lock with the process.
set -euo pipefail

CEILING=3
STATE=/home/drew/.local/state/hwb-cap
CONFIG="${HWB_CAP_CONFIG:-$STATE/max-concurrent}"   # the path may move (the refusal proof uses it); CEILING may not

refuse() { echo "hwb-cap: refused: $*" >&2; exit 78; }

read_cap() {
  [ -f "$CONFIG" ] || refuse "no cap setting at $CONFIG (write an integer 1..$CEILING there)"
  local cap; cap=$(head -n1 "$CONFIG" | tr -d '[:space:]')
  [[ "$cap" =~ ^[0-9]+$ ]] || refuse "cap setting '$cap' at $CONFIG is not an integer"
  (( cap >= 1 && cap <= CEILING )) || refuse "cap setting $cap at $CONFIG is outside 1..$CEILING"
  echo "$cap"
}

cmd=${1:-}; shift || true
case "$cmd" in
  live)
    mkdir -p "$STATE/slots"
    for f in "$STATE"/slots/*; do
      [ -e "$f" ] || continue
      if ! flock -n "$f" true 2>/dev/null; then echo "$(basename "$f") $(cat "$f" 2>/dev/null)"; fi
    done
    ;;
  run)
    label=""
    if [ "${1:-}" = "--label" ]; then label=$2; shift 2; fi
    [ "${1:-}" = "--" ] && shift
    [ $# -gt 0 ] || refuse "no command given"
    cap=$(read_cap)
    mkdir -p "$STATE/slots"
    while :; do
      for ((n = 0; n < cap; n++)); do
        slot="$STATE/slots/$n"
        exec {fd}>>"$slot"
        if flock -n "$fd"; then
          printf '%s pid=%s since=%s label=%s\n' "$(hostname)" "$$" "$(date -u +%FT%TZ)" "${label:-$1}" > "$slot"
          echo "hwb-cap: slot $n of $cap acquired at $(date -u +%FT%TZ) for ${label:-$1}" >&2
          set +e; "$@"; rc=$?; set -e
          : > "$slot"
          echo "hwb-cap: slot $n released at $(date -u +%FT%TZ) rc=$rc" >&2
          exit "$rc"
        fi
        exec {fd}>&-
      done
      sleep 5
    done
    ;;
  *) refuse "usage: hwb-cap run [--label L] -- <command...> | hwb-cap live" ;;
esac
