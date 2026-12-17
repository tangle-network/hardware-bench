#!/usr/bin/env bash
# One-off: what a Tangle Sandbox run (beelink-gate, BEELINK_GATE_SANDBOX=only) gives this family's work: the box's tools,
# and how a container of the toolchain's base image can reach the Ubuntu archive through the box's egress gateway (name
# resolution, proxy, CA). Prints nothing secret (the proxy's credentials, if any, are left out). usage: tools/sandbox-probe.sh
set -uo pipefail
BASE=ubuntu:24.04@sha256:71ce974fca8456629225ce15108a7d8907a5a24da3afc1d45936d043dbf0d8eb
NAMES="archive.ubuntu.com security.ubuntu.com snapshot.ubuntu.com ppa.launchpadcontent.net keyserver.ubuntu.com registry-1.docker.io"
date -u; id; nproc; free -m | sed -n 2p; df -h /tmp | tail -1
cat > /tmp/px.py <<'EOF'
import os, urllib.parse as u
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "NO_PROXY", "no_proxy"):
    v = os.environ.get(k)
    if v is None:
        print(k + "=unset", end=" ")
        continue
    p = u.urlsplit(v if "://" in v else "http://" + v)
    user = "yes" if p.username else "no"
    print(k + "=" + p.scheme + "://" + str(p.hostname) + ":" + str(p.port) + " user=" + user, end=" ")
print()
EOF
echo "box proxy env: $(python3 /tmp/px.py)"
CA=$(ls /run/sidecar-agent-ca-*/NODE_EXTRA_CA_CERTS.pem 2>/dev/null | head -1); echo "egress CA: ${CA:-none}"
echo "== box"; echo "resolv.conf: $(grep -v '^#' /etc/resolv.conf | tr '\n' ';')  my ipv4: $(hostname -I 2>/dev/null)  route: $(tr -s ' ' < /proc/net/route | cut -d' ' -f1-3,8 | tr '\n' ';')"
for n in $NAMES; do echo "box getent $n: $(getent ahostsv4 "$n" 2>/dev/null | awk '{print $1}' | sort -u | head -3 | tr '\n' ' ')"; done
command -v docker >/dev/null || { echo "no docker"; exit 0; }
docker info >/dev/null 2>&1 || { echo "no daemon"; exit 0; }
echo "daemon proxies: $(docker info --format '{{.HTTPProxy}} | {{.HTTPSProxy}} | {{.NoProxy}}' 2>/dev/null | sed -E 's#//[^@/]*@#//<user>@#')"
docker pull -q "$BASE" >/dev/null 2>&1 && echo "pulled $BASE"
PH=$(python3 -c 'import os,urllib.parse as u
v = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or ""
p = u.urlsplit(v if "://" in v else "http://" + v); print(p.hostname, p.port)' 2>/dev/null)
echo "proxy host:port ${PH:-none}"
GW=$(getent ahostsv4 archive.ubuntu.com 2>/dev/null | awk '{print $1}' | head -1); echo "gateway ip ${GW:-none}"
ENV=(); for v in http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY; do [ -n "${!v:-}" ] && ENV+=(-e "$v"); done
[ -n "$CA" ] && ENV+=(-v "$CA":/egress-ca.pem:ro)
ADD=(); for n in $NAMES; do [ -n "$GW" ] && ADD+=(--add-host "$n:$GW"); done
PROBE='echo "container ipv4: $(hostname -I)  route: $(tr -s " " < /proc/net/route | cut -d" " -f1-3,8 | tr "\n" ";")"
echo "container resolv.conf: $(grep -v "^#" /etc/resolv.conf | tr "\n" ";")"
for t in "__GW__:443" "__GW__:80" "__PH__" "__GW__:53"; do h=${t%%:*}; p=${t##*:}
  if timeout 8 bash -c "exec 3<>/dev/tcp/$h/$p" 2>/dev/null; then echo "tcp $t open"; else echo "tcp $t closed/timeout"; fi; done
echo "dns via __GW__: $(timeout 6 getent ahostsv4 archive.ubuntu.com 2>/dev/null | awk "{print \$1}" | head -1)"
if timeout 8 bash -c "exec 3<>/dev/tcp/__PH__" 2>/dev/null; then
  R=$(timeout 15 bash -c "exec 3<>/dev/tcp/__PH__; printf \"CONNECT archive.ubuntu.com:443 HTTP/1.1\r\nHost: archive.ubuntu.com:443\r\n\r\n\" >&3; head -1 <&3" 2>&1 | tr -d "\r"); echo "proxy CONNECT: $R"
fi'
echo "== container (no proxy env, add-host gateway)"; PROBE="${PROBE//__GW__/$GW}"; PROBE="${PROBE//__PH__/${PH:-none}}"
timeout 90 docker run --rm "${ADD[@]}" "$BASE" bash -c "$PROBE" 2>&1 | cut -c1-300
echo "== container (dns gateway, no proxy env)"; timeout 90 docker run --rm --dns "$GW" "$BASE" bash -c "$PROBE" 2>&1 | cut -c1-300
echo "probe exit ok"; date -u
