# hardware-bench toolchain, pinned by nixpkgs revision. Every solver graders and agents use, CPU-only, free.
#   nix-build images/toolchain/toolchain.nix -o result-toolchain   (then put result-toolchain/bin on PATH)
let
  rev = "b6018f87da91d19d0ab4cf979885689b469cdd41"; # nixos-25.11, 2026-06-30
  pkgs = import (builtins.fetchTarball "https://github.com/NixOS/nixpkgs/archive/${rev}.tar.gz") { };
  py = pkgs.python3.withPackages (p: with p; [ numpy scipy h5py matplotlib python-openems gmsh ]);
in
pkgs.buildEnv {
  name = "hwbench-toolchain";
  paths = with pkgs; [
    ngspice       # power stages: switching transient and averaged loop gain
    openems       # RF antennas and microstrip passives (FDTD)
    csxcad
    gmsh          # meshing for thermal
    elmerfem      # thermal (heat equation), steady and transient
    calculix-ccx  # thermal cross-check
    py
    bash coreutils findutils gnugrep gnused gawk jq
  ];
}
