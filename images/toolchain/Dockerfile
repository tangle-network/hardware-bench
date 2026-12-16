# hardware-bench toolchain: every solver the graders and the agents use, CPU-only, free.
# Pinned by base image tag, an Ubuntu archive snapshot date, and the Elmer PPA package version.
FROM ubuntu:24.04

ARG APT_SNAPSHOT=20261201T000000Z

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
