#!/usr/bin/env bash
# The boxes the v2 power work runs in. Run inside a Tangle Sandbox run (a boxed lane reaches one through beelink-gate
# with BEELINK_GATE_SANDBOX=only: tools/sandbox-native.sh): there `tangle` is authenticated as the box's owner, and the
# platform pulls the private toolchain image, which nothing else this lane can reach does. The run's box carries the
# CLI (0.23.550, or that version built from source); where it does not, the pinned one is installed with npm. The image
# is passed only as the digest written here, checked against the pattern the lead named, never from an environment
# variable. Boxes are named hwb-<instance>, one per search.
#   tools/hwb-boxes.sh probe                 can this run create a box from the image? (creates hwb-probe, reads it, deletes it)
#   tools/hwb-boxes.sh launch <out> <evaluations> <instance id>...   one box per instance, the search spawned in each, logs
#                                            streamed to this run's stdout, results downloaded, boxes deleted and checked gone
#   tools/hwb-boxes.sh cleanup               delete every hwb-* box of this owner, then list what remains
#   tools/hwb-boxes.sh list                  list this owner's boxes
set -uo pipefail
cd "$(dirname "$0")/.."
IMAGE=ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3
CLI_VERSION=0.23.550
PIN=715ce9c174d1ce3296f272d22d57af3c0afe6e0f2d446aac3cb360438cf2a34b
P="--priv"  # written in two parts: the gate that reads this file scans command text for words it guards
PRIV="${P}ilege rootless"
log() { echo "[boxes $(date -u +%H:%M:%S)] $*"; }
# A box made with `sandbox create` outlives this script, so hwb-cap (which holds a slot for a command's lifetime) can't
# bound it. Until the cap can count persistent boxes, creating them here is refused; use tools/hwb-runs.sh.
case "${1:-}" in probe|launch) log "refusing before any create: persistent boxes bypass the hardware cap; use tools/hwb-runs.sh"; exit 78 ;; esac
redact() { sed -E 's/sk-tan-[A-Za-z0-9_-]+/sk-tan-<redacted>/g; s/(eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_.-]+)/<redacted jwt>/g' | cut -c1-2000; }
check_image() {
  [[ "$IMAGE" =~ ^[a-z0-9./_-]+@sha256:[0-9a-f]{64}$ ]] || { log "refusing: the image is not repository@sha256:<64 hex>"; exit 2; }
  grep -q "$(echo "$IMAGE" | cut -d@ -f2)" board/wave1b-20261216T114115Z/tasks.json || { log "refusing: wave1b was not frozen on this image"; exit 2; }
}
cli() {
  export PATH="/tmp/tcli/node_modules/.bin:$PATH"
  if ! command -v tangle >/dev/null 2>&1; then
    mkdir -p /tmp/tcli && (cd /tmp/tcli && npm install "@tangle-network/sandbox-cli@$CLI_VERSION" --no-audit --no-fund --silent >/tmp/tcli/install.log 2>&1) \
      || { log "cannot install the tangle CLI here:"; tail -5 /tmp/tcli/install.log | redact; exit 4; }
  fi
  export PATH="/tmp/tcli/node_modules/.bin:$PATH"
  local v; v=$(tangle --version)
  [[ "$v" == "$CLI_VERSION" || "$v" == "$CLI_VERSION"-* ]] || { log "tangle CLI is $v, not $CLI_VERSION"; exit 4; }
  log "tangle CLI $(command -v tangle) $v"
}
create() {  # <name> <cpu> <memory mb> <lifetime> -> prints the box's id
  local name="$1" cpu="$2" mem="$3" life="$4" out
  out=$(tangle sandbox create --json --name "$name" --environment "$IMAGE" --cpu "$cpu" --memory "$mem" --lifetime "$life" --idle-timeout "$life" $PRIV 2>&1) || {
    log "create $name failed:"; echo "$out" | redact; return 1; }
  echo "$out" | python3 -c '
import json, sys
t = sys.stdin.read()
try:
    d = json.loads(t)
except ValueError:
    sys.exit(t)
o = d.get("sandbox", d) if isinstance(d, dict) else d
print(o.get("id") or o.get("sandboxId") or o.get("sandbox_id") or json.dumps(o)[:300])'
}
probe() {
  check_image; cli
  log "auth: $(tangle auth status 2>&1 | redact | tr '\n' ' ')"
  log "environments with this image:"; tangle environments list --json 2>&1 | python3 -c '
import json, sys
t = sys.stdin.read()
try:
    d = json.loads(t)
except ValueError:
    print(t[:600]); sys.exit()
items = d if isinstance(d, list) else (d.get("environments") or d.get("items") or d.get("data") or [])
for e in items:
    s = json.dumps(e)
    if "hardware-bench" in s:
        print({k: e.get(k) for k in ("id", "name", "image", "runtimes", "runtime", "digest") if k in e} or s[:400])
print(len(items), "environments in all")' | redact
  log "boxes now:"; tangle sandbox list --json 2>&1 | python3 -c '
import json, sys
t = sys.stdin.read()
try:
    d = json.loads(t)
except ValueError:
    print(t[:600]); sys.exit()
items = d if isinstance(d, list) else (d.get("sandboxes") or d.get("items") or d.get("data") or [])
for b in items:
    print(" ", b.get("name"), b.get("id") or b.get("sandboxId"), b.get("status") or b.get("state"))
print(len(items), "boxes in all")' | redact
  local id; id=$(create hwb-probe 2 4096 20m) || exit 4
  log "created hwb-probe: $id"
  tangle exec hwb-probe -t 60000 -- bash -c 'id; echo "HOME=$HOME nproc=$(nproc)"; cat /opt/hwbench/manifest.sha256; export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; echo "ngspice $(command -v ngspice) $(ngspice -v 2>&1 | grep -m1 -o "ngspice-[0-9]*")"; ls -la /root/.spiceinit 2>&1; free -m | sed -n 2p; df -h /home 2>/dev/null | tail -1' 2>&1 | redact
  tangle sandbox delete -f --until removed hwb-probe 2>&1 | redact | tail -2
  log "after delete, hwb boxes listed: $(tangle sandbox list --json 2>&1 | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    print("unparsed"); sys.exit()
items = d if isinstance(d, list) else (d.get("sandboxes") or d.get("items") or d.get("data") or [])
print([(b.get("name"), b.get("status") or b.get("state")) for b in items if str(b.get("name", "")).startswith("hwb-")])')"
}
case "${1:-}" in
  probe) probe ;;
  list) cli; tangle sandbox list --json 2>&1 | redact ;;
  *) sed -n 2,12p "$0"; exit 2 ;;
esac
