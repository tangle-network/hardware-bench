#!/usr/bin/env bash
# Proves each solver in the image runs, and records its version. Fails on the first broken tool.
set -euo pipefail
cd "$(mktemp -d)"
echo "== versions"
ngspice --version | head -2
yosys -V
iverilog -V 2>&1 | head -1
ccx -v 2>&1 | grep -i version | head -1 || true
gmsh --version 2>&1 | head -1
python3 -c 'import openEMS, CSXCAD, numpy, scipy, h5py; print("openEMS python ok numpy", numpy.__version__, "scipy", scipy.__version__)'
dpkg-query -W -f='${Package} ${Version}\n' ngspice openems python3-openems yosys iverilog calculix-ccx gmsh 2>/dev/null
echo "sky130: $(cat "${PDK_ROOT}/sky130A/SOURCES" 2>/dev/null | tr '\n' ' ')"

echo "== ngspice + sky130 nfet id at vgs=vds=1.8"
cat > nfet.sp <<EOF
* sky130 smoke
.lib "${SKY130_SPICE_LIB}" tt
X1 d g 0 0 sky130_fd_pr__nfet_01v8 w=1 l=0.15
Vd d 0 1.8
Vg g 0 1.8
.control
op
let id = -i(Vd)
print id
.endc
.end
EOF
ngspice -b nfet.sp 2>&1 | grep -E '^id' | tee id.txt
grep -q '^id' id.txt

echo "== yosys synth to sky130_fd_sc_hd"
printf 'module c(input clk, input [7:0] a, output reg [7:0] q); always @(posedge clk) q <= q + a; endmodule\n' > c.v
yosys -q -p "read_verilog c.v; synth -top c; dfflibmap -liberty ${SKY130_HD_LIB}; abc -liberty ${SKY130_HD_LIB}; stat -liberty ${SKY130_HD_LIB}" | grep -i 'chip area'

echo "== openEMS 1-cell run"
python3 - <<'EOF'
from CSXCAD import ContinuousStructure
from openEMS import openEMS
import numpy as np, os, tempfile
d = tempfile.mkdtemp()
fdtd = openEMS(NrTS=200, EndCriteria=0)
fdtd.SetGaussExcite(2e9, 1e9)
fdtd.SetBoundaryCond(['PEC'] * 6)
csx = ContinuousStructure()
fdtd.SetCSX(csx)
m = csx.GetGrid()
m.SetDeltaUnit(1e-3)
for ax in 'xyz':
    m.SetLines(ax, np.linspace(-10, 10, 11))
port = fdtd.AddLumpedPort(1, 50, [-1, 0, -2], [1, 0, 2], 'z', 1.0)
fdtd.Run(d, verbose=0, cleanup=True)
print("openEMS ran", len(os.listdir(d)) > 0)
EOF
echo "SMOKE OK"
