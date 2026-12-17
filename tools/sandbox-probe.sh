#!/usr/bin/env bash
# One-off: what a Tangle Sandbox run (beelink-gate, BEELINK_GATE_SANDBOX=only) gives this family's work.
# Prints the box's tools, the image-by-digest reachability and nothing secret. usage: tools/sandbox-probe.sh
set -uo pipefail
IMG="ghcr.io/tangle-network/hardware-bench-toolchain@sha256:7efc5d72f635ddb1d7c994de27aab4caa8f9ca196a87ca8c28111d5a0626eeb3"
date -u; id; nproc; free -m | sed -n 2p; df -h /tmp /home 2>/dev/null | tail -2
echo "PATH=$PATH" | cut -c1-300
for t in docker podman ngspice python3 pip3 apt-get skopeo umoci crane oras nerdctl; do echo "tool $t=$(command -v "$t" 2>/dev/null || echo none)"; done
ngspice --version 2>&1 | grep -i 'ngspice-' | head -1
python3 -c 'import sys; print("python", sys.version.split()[0])'
for m in numpy scipy pymoo; do python3 -c "import $m; print('$m', $m.__version__)" 2>&1 | tail -1; done
echo "proxy ${HTTPS_PROXY:+HTTPS_PROXY-set}${https_proxy:+ https_proxy-set}"; ls /run/sidecar-agent-ca-* 2>/dev/null | head -2
cat /etc/os-release | head -2; ls /usr/share/keyrings 2>&1 | head -3
echo "image /opt/hwbench: $(ls /opt/hwbench 2>&1 | head -3 | tr '\n' ' ')"
timeout 20 docker info 2>&1 | sed -n '1,4p'
timeout 60 docker manifest inspect "$IMG" 2>&1 | sed -n '1,3p' | cut -c1-200
echo "probe exit ok"; date -u
