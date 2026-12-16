# hardware-bench toolchain: every solver the graders and the agents use, CPU-only, free.
# Pinned three ways: base image tag, an Ubuntu archive snapshot date, and the sky130 PDK hash.
FROM ubuntu:24.04

ARG APT_SNAPSHOT=20261201T000000Z
ARG VOLARE_VERSION=0.20.6
ARG SKY130_HASH=0fe599b2afb6708d281543108caf8310912f54af

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PDK_ROOT=/opt/pdk \
    PDK=sky130A \
    HWBENCH_TOOLCHAIN=1

# Solvers from the Ubuntu archive at a fixed snapshot so a rebuild resolves the same versions.
RUN apt-get update --snapshot "${APT_SNAPSHOT}" \
 && apt-get install -y --no-install-recommends --snapshot "${APT_SNAPSHOT}" \
      ca-certificates curl git jq less nano procps time unzip xz-utils zstd \
      build-essential \
      python3 python3-pip python3-venv python3-numpy python3-scipy python3-h5py python3-matplotlib \
      ngspice \
      openems python3-openems python3-csxcad \
      yosys iverilog \
      calculix-ccx gmsh \
 && rm -rf /var/lib/apt/lists/*

# SkyWater sky130 open PDK (ngspice models + standard-cell liberty) at a fixed open_pdks build.
RUN python3 -m venv /opt/volare \
 && /opt/volare/bin/pip install --no-cache-dir "volare==${VOLARE_VERSION}" \
 && /opt/volare/bin/volare enable --pdk sky130 --pdk-root "${PDK_ROOT}" "${SKY130_HASH}" \
 && rm -rf "${PDK_ROOT}"/volare/sky130/versions/*/sky130B \
 && test -f "${PDK_ROOT}/sky130A/libs.tech/ngspice/sky130.lib.spice"

# ngspice settings sky130 needs (HSPICE-compatible parsing, model-check off for speed).
RUN printf 'set ngbehavior=hsa\nset ng_nomodcheck\nset num_threads=4\n' > /etc/skel/.spiceinit \
 && cp /etc/skel/.spiceinit /root/.spiceinit \
 && mkdir -p /usr/share/ngspice/scripts \
 && cp /etc/skel/.spiceinit /usr/share/ngspice/scripts/spinit.hwbench

ENV SKY130_SPICE_LIB=/opt/pdk/sky130A/libs.tech/ngspice/sky130.lib.spice \
    SKY130_HD_LIB=/opt/pdk/sky130A/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib

COPY smoke.sh /opt/hwbench/smoke.sh
RUN /opt/hwbench/smoke.sh > /opt/hwbench/toolchain-versions.txt 2>&1 || (cat /opt/hwbench/toolchain-versions.txt; exit 1)

WORKDIR /app
