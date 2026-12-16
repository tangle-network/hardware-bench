#!/usr/bin/env bash
# Dev loop on a sandbox gate: install the pinned toolchain (images/toolchain/install.sh) into stock
# ubuntu:24.04 through the sandbox's egress proxy, then run a command in that container at /w.
# usage: tools/gate-dev.sh <command...>
set -euo pipefail
cd "$(dirname "$0")/.."
date -u
BASE="${HWBENCH_BASE:-ubuntu:24.04}"
docker pull -q "$BASE" >/dev/null && docker image inspect "$BASE" --format "base {{index .RepoDigests 0}}"
PROXY="${HTTPS_PROXY:-${https_proxy:-}}"
python3 -c 'import sys,urllib.parse as u; p=u.urlsplit(sys.argv[1]); print("proxy", p.scheme+"://"+(p.hostname or "")+":"+str(p.port or ""))' "$PROXY"
CA="$(ls /run/sidecar-agent-ca-*/NODE_EXTRA_CA_CERTS.pem 2>/dev/null | head -1 || true)"
ARGS=(--rm -e HWBENCH_THREADS="$(nproc)" -e http_proxy="${HTTP_PROXY:-$PROXY}" -e https_proxy="$PROXY"
      -e HTTP_PROXY="${HTTP_PROXY:-$PROXY}" -e HTTPS_PROXY="$PROXY" -e no_proxy="${NO_PROXY:-}" -v "$PWD":/w -w /w)
[ -n "$CA" ] && ARGS+=(-v "$CA":/egress-ca.pem:ro -e HWBENCH_EXTRA_CA=/egress-ca.pem)
docker run "${ARGS[@]}" "$BASE" bash -c \
  "images/toolchain/install.sh > /tmp/install.log 2>&1 || { tail -60 /tmp/install.log; exit 4; }; export PYTHONPATH=/w; $*" 2>&1
