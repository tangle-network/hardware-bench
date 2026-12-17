#!/usr/bin/env bash
# One-off: what a Tangle Sandbox run (beelink-gate, BEELINK_GATE_SANDBOX=only) gives this family's work: the box's tools,
# and how a container of the toolchain's base image reaches the Ubuntu archive through the box's egress proxy (name
# resolution, proxy, CA). Prints nothing secret (the proxy's credentials, if any, are left out). usage: tools/sandbox-probe.sh
set -uo pipefail
BASE=ubuntu:24.04@sha256:71ce974fca8456629225ce15108a7d8907a5a24da3afc1d45936d043dbf0d8eb
NAMES="archive.ubuntu.com security.ubuntu.com snapshot.ubuntu.com ppa.launchpadcontent.net keyserver.ubuntu.com registry-1.docker.io"
date -u; id; nproc; free -m | sed -n 2p; df -h /tmp | tail -1
echo "proxy: $(python3 -c 'import os,urllib.parse as u
for k in ("HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","NO_PROXY","no_proxy"):
    v=os.environ.get(k)
    if v is None: print(k+"=unset", end=" "); continue
    p=u.urlsplit(v if "://" in v else "http://"+v)
    print(f"{k}={p.scheme}://{p.hostname}:{p.port} user={'yes' if p.username else 'no'}", end=" ")
print()')"
CA=$(ls /run/sidecar-agent-ca-*/NODE_EXTRA_CA_CERTS.pem 2>/dev/null | head -1); echo "egress CA: ${CA:-none}"
echo "== box"; echo "resolv.conf: $(grep -v '^#' /etc/resolv.conf | tr '\n' ';')"
for n in $NAMES; do echo "box getent $n: $(getent ahostsv4 "$n" 2>/dev/null | awk '{print $1}' | sort -u | head -3 | tr '\n' ' ')"; done
for u in http://archive.ubuntu.com/ubuntu/dists/noble/InRelease https://snapshot.ubuntu.com/ubuntu/20261216T050000Z/dists/noble/InRelease; do
  echo "box curl $u: $(timeout 40 curl -sS -o /dev/null -w '%{http_code} %{remote_ip} %{time_total}s' "$u" 2>&1 | tail -c 200)"; done
command -v docker >/dev/null || { echo "no docker"; exit 0; }
docker info >/dev/null 2>&1 || { echo "no daemon"; exit 0; }
docker pull -q "$BASE" >/dev/null 2>&1 && echo "pulled $BASE"
ENV=(); for v in http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY; do [ -n "${!v:-}" ] && ENV+=(-e "$v"); done
[ -n "$CA" ] && ENV+=(-v "$CA":/egress-ca.pem:ro)
ADD=(); for n in $NAMES; do ip=$(getent ahostsv4 "$n" 2>/dev/null | awk '{print $1}' | head -1); [ -n "$ip" ] && ADD+=(--add-host "$n:$ip"); done
echo "container add-host entries: ${#ADD[@]}"
for variant in plain addhost; do
  A=(); [ "$variant" = addhost ] && A=("${ADD[@]}")
  echo "== container ($variant)"
  timeout 150 docker run --rm "${ENV[@]}" "${A[@]}" "$BASE" bash -c '
    echo "resolv.conf: $(grep -v "^#" /etc/resolv.conf | tr "\n" ";")"
    echo "getent archive.ubuntu.com: $(getent ahostsv4 archive.ubuntu.com 2>/dev/null | awk "{print \$1}" | head -1)"
    export DEBIAN_FRONTEND=noninteractive
    sed -i "s#http://#https://#g" /etc/apt/sources.list.d/ubuntu.sources
    printf "Acquire::https::CaInfo \"/egress-ca.pem\";\nAcquire::https::Proxy \"%s\";\nAcquire::https::Timeout \"30\";\n" "$https_proxy" > /etc/apt/apt.conf.d/99probe
    [ "$1" = plain ] && DBG="-o Debug::Acquire::https=true"
    apt-get $DBG update 2>&1 | tail -12
    echo "apt exit ${PIPESTATUS[0]}"' _ "$variant" 2>&1 | cut -c1-300
done
echo "probe exit ok"; date -u
