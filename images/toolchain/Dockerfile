# hardware-bench toolchain: every solver the graders and the agents use, CPU-only, free.
# Pinned by base image tag, an Ubuntu archive snapshot date, and the Elmer PPA package version.
FROM ubuntu:24.04

ARG APT_SNAPSHOT=20261201T000000Z

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    HWBENCH_TOOLCHAIN=1 \
    OMP_NUM_THREADS=4

# Solvers from the Ubuntu archive at a fixed snapshot so a rebuild resolves the same versions.
#  ngspice      power stages (switching transient, loop gain)
#  openEMS      RF antennas and microstrip passives (FDTD)
#  gmsh         meshing for the thermal family
#  calculix-ccx thermal cross-check solver
RUN apt-get update --snapshot "${APT_SNAPSHOT}" \
 && apt-get install -y --no-install-recommends --snapshot "${APT_SNAPSHOT}" \
      ca-certificates curl git jq less nano procps time unzip xz-utils zstd gnupg software-properties-common \
      build-essential \
      python3 python3-pip python3-venv python3-numpy python3-scipy python3-h5py python3-matplotlib \
      ngspice \
      openems python3-openems python3-csxcad \
      gmsh python3-gmsh \
      calculix-ccx \
 && rm -rf /var/lib/apt/lists/*

# Elmer FEM (thermal family) from the CSC Elmer PPA.
RUN add-apt-repository -y ppa:elmer-csc-ubuntu/elmer-csc-ppa \
 && apt-get update \
 && apt-get install -y --no-install-recommends elmerfem-csc \
 && rm -rf /var/lib/apt/lists/*

RUN printf 'set ngbehavior=ltpsa\nset num_threads=4\n' > /etc/skel/.spiceinit \
 && cp /etc/skel/.spiceinit /root/.spiceinit

COPY smoke.sh /opt/hwbench/smoke.sh
RUN /opt/hwbench/smoke.sh > /opt/hwbench/toolchain-versions.txt 2>&1 || (cat /opt/hwbench/toolchain-versions.txt; exit 1)

WORKDIR /app
