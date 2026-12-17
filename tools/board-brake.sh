#!/usr/bin/env bash
# board-brake: the running brake for the wave-1 board's Docker boxes (lead 0fbe4522, 17 Dec).
#
# Every 60 s: list our running board boxes (name board-*), read each box's host (connection.hostUrl) and that host's CPU
# (tangle-ops orchestrators capacity). If any sits on a host above BRAKE_PCT (70), set <state>/hold/board, so hwb-cap
# starts no new board box; clear it once every board box is on a host at or under the limit (or none is running).
# Running cells are never cancelled here: a cancelled cell loses a paid agent attempt and lands as an infra error in
# the board record. A board box whose host is unknown, or a capacity read that fails, also holds (fail closed).
# One line per check goes to the log given as $1 (BOARD-BRAKE time hold=0|1 box=host:cpu ...).
set -u
log=${1:-/home/drew/lanes/hardware-bench/logs/board-brake.log}
BRAKE_PCT=70
STATE=/home/drew/.local/state/hwb-cap
mkdir -p "$STATE/hold"
T=(env TANGLE_PROFILE=braid-prod tangle)
while :; do
  cap=$(timeout 60 tangle-ops orchestrators capacity 2>/dev/null)
  boxes=$("${T[@]}" sandbox list --json 2>/dev/null | python3 -I -c '
import json, sys
d = json.load(sys.stdin); d = d.get("sandboxes", d) if isinstance(d, dict) else d
for s in d:
    if str(s.get("status")).lower() in ("running", "active", "creating", "starting") and str(s.get("name", "")).startswith("board-"):
        print(s.get("id"))' 2>/dev/null)
  hold=0 detail=""
  [ -n "$cap" ] || hold=1 detail="capacity-unreadable"
  for b in $boxes; do
    url=$("${T[@]}" sandbox get "$b" --json 2>/dev/null | python3 -I -c 'import json,sys; d=json.load(sys.stdin); d=d.get("sandbox",d); print((d.get("connection") or {}).get("hostUrl") or "")' 2>/dev/null)
    host=""
    if [[ $url =~ ^https://([0-9]+)\.h\.us1\.tangle\.sh ]]; then host="us1-ovh-${BASH_REMATCH[1]}"
    elif [[ $url =~ ^https://([0-9]+)\.h\.eu1\.tangle\.sh ]]; then host="production-host-agent-${BASH_REMATCH[1]}"; fi
    pct=$(awk -v h="$host" '$1 == h { print $3; exit }' <<< "$cap")
    detail="$detail $b=${host:-unknown}:${pct:--}"
    if [ -z "$pct" ] || awk -v p="$pct" -v l="$BRAKE_PCT" 'BEGIN { exit !(p > l) }'; then hold=1; fi
  done
  if [ "$hold" = 1 ]; then touch "$STATE/hold/board"; else rm -f "$STATE/hold/board"; fi
  echo "BOARD-BRAKE $(date -u +%FT%TZ) hold=$hold${detail:- no-board-boxes}" >> "$log"
  sleep 60
done
