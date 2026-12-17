#!/usr/bin/env bash
# One-off: how a Tangle Sandbox run's box (beelink-gate, BEELINK_GATE_SANDBOX=only) is authenticated to the tangle CLI: the
# variable and file NAMES it carries (no values) and what the CLI answers. usage: tools/sandbox-auth-probe.sh
set -uo pipefail
date -u; id; echo "HOME=$HOME"; echo "PATH=$PATH"
echo "== variable names (values left out)"; env | cut -d= -f1 | sort | tr '\n' ' '; echo
echo "== ~/.tangle, ~/.config"; ls -la ~/.tangle ~/.config 2>&1 | head -12
echo "== /run"; ls -la /run 2>&1 | head -30
echo "== /etc/tangle*"; ls -la /etc/tangle* 2>&1 | head
echo "== cli"; command -v tangle; tangle --version
tangle auth status --json 2>&1 | sed -E 's/sk-[A-Za-z0-9_-]+/sk-<redacted>/g; s/"(apiKey|token|key|secret)[^"]*": *"[^"]*"/"\1": "<redacted>"/g' | cut -c1-1200
echo "== list"; tangle sandbox list --json 2>&1 | sed -E 's/sk-[A-Za-z0-9_-]+/sk-<redacted>/g' | cut -c1-600
echo "== where the cli is and what sits beside it"; d=$(dirname "$(command -v tangle)"); ls "$d" | tr '\n' ' '; echo; ls -la /usr/local/sidecar-bin 2>/dev/null | head -20
echo "probe exit ok"
