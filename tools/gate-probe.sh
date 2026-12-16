#!/usr/bin/env bash
# One-off probe: solvers already on the sandbox host.
set -uo pipefail
cat /etc/os-release | head -2; ldd --version | head -1
ls /nix/profile/bin | grep -iE 'ngspice|xyce|openems|elmer|ccx|calculix|gmsh|kicad|python|octave|meep|freecad|paraview|yosys|iverilog' | tr '\n' ' '; echo
ngspice --version 2>&1 | head -2
python3 -c 'import sys; print(sys.version)'; pip list 2>/dev/null | grep -iE 'numpy|scipy|h5py|gmsh|openems|csxcad|matplotlib|scikit|meep|pyelmer|meshio' | tr '\n' ';'; echo
for m in openEMS CSXCAD gmsh h5py meep; do python3 -c "import $m; print('$m ok')" 2>&1 | tail -1; done
ls -d /nix/store/*openems* /nix/store/*elmer* /nix/store/*calculix* 2>/dev/null | head
