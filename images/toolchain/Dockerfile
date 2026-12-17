# hardware-bench toolchain: every solver the graders and the agents use, CPU-only, free.
# Pinned by base image tag, an Ubuntu archive snapshot date, and the Elmer PPA package version.
# ubuntu:24.04 as published 2026-12-16T04:04Z; the apt snapshot below must not predate it, or apt would need downgrades.
FROM ubuntu:24.04@sha256:71ce974fca8456629225ce15108a7d8907a5a24da3afc1d45936d043dbf0d8eb

# Firecracker's image builder adds the sandbox user at uid/gid 1000 and refuses an image where another account already
# holds them (IMAGE_ACCOUNT_CONFLICT); Ubuntu 24.04 ships 'ubuntu' at 1000:1000. Docker never minded. (image-builds, 17 Dec)
RUN userdel --remove ubuntu
# Firecracker's default (sudo) boot idmaps the box user and needs a subordinate uid/gid range for it; ubuntu's range
# left with ubuntu, so give the sandbox user (agent, uid 1000) one. Without it only 2-vCPU warm-pool boxes start.
RUN printf 'agent:100000:65536\n' | tee -a /etc/subuid /etc/subgid >/dev/null

ARG APT_SNAPSHOT=20261216T050000Z

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    HWBENCH_TOOLCHAIN=1 \
    OMP_NUM_THREADS=4

# Solvers: ngspice (power), openEMS (RF), gmsh + Elmer (thermal), CalculiX (thermal cross-check).
# Pinned by the Ubuntu archive snapshot date in install.sh.
COPY install.sh /opt/hwbench/install.sh
RUN APT_SNAPSHOT="${APT_SNAPSHOT}" /opt/hwbench/install.sh

# openEMS + CSXCAD from a pinned source commit (its own layer, so solver-only changes keep the apt layer cached).
COPY openems.sh /opt/hwbench/openems.sh
RUN /opt/hwbench/openems.sh

COPY smoke.sh /opt/hwbench/smoke.sh
RUN /opt/hwbench/smoke.sh > /opt/hwbench/toolchain-versions.txt 2>&1 || (cat /opt/hwbench/toolchain-versions.txt; exit 1)

WORKDIR /app
