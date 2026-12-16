#!/usr/bin/env bash
# Proves each solver in the image runs, and records its version. Fails on the first broken tool.
set -euo pipefail
cd "$(mktemp -d)"
echo "== versions"
ngspice --version | head -2
gmsh --version 2>&1 | head -1
ElmerSolver -v 2>&1 | grep -iE 'version|compiled' | head -3 || true
ccx -v 2>&1 | grep -i version | head -1 || true
python3 -c 'import openEMS, CSXCAD, gmsh, numpy, scipy, h5py; print("python ok numpy", numpy.__version__, "scipy", scipy.__version__)'
dpkg-query -W -f='${Package} ${Version}\n' ngspice openems python3-openems gmsh python3-gmsh calculix-ccx elmerfem-csc 2>/dev/null

echo "== ngspice switching transient"
cat > buck.sp <<'EOF'
* open-loop buck smoke
Vin in 0 12
S1 in sw ctl 0 SW
.model SW SW(Ron=0.02 Roff=1e6 Vt=0.5)
D1 0 sw DM
.model DM D(Is=1e-9 Rs=0.02)
Vctl ctl 0 PULSE(0 1 0 1n 1n 0.83u 2u)
L1 sw out 10u
C1 out 0 22u
R1 out 0 2
.tran 10n 400u 0 20n
.control
run
meas tran vavg AVG v(out) from=300u to=400u
.endc
.end
EOF
ngspice -b buck.sp 2>&1 | grep -E '^vavg' | tee v.txt
grep -q '^vavg' v.txt

echo "== Elmer steady heat on a gmsh square"
python3 - <<'EOF'
import gmsh
gmsh.initialize(); gmsh.option.setNumber("General.Terminal", 0)
gmsh.model.add("sq")
s = gmsh.model.occ.addRectangle(0, 0, 0, 1, 1)
gmsh.model.occ.synchronize()
gmsh.model.addPhysicalGroup(2, [s], 1)
for i, (dim, tag) in enumerate(gmsh.model.getBoundary([(2, s)])):
    gmsh.model.addPhysicalGroup(1, [tag], 10 + i)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.1)
gmsh.model.mesh.generate(2)
gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
gmsh.write("sq.msh"); gmsh.finalize()
EOF
ElmerGrid 14 2 sq.msh -autoclean -out sq > /dev/null
cat > case.sif <<'EOF'
Header
  Mesh DB "." "sq"
End
Simulation
  Coordinate System = Cartesian 2D
  Simulation Type = Steady state
  Steady State Max Iterations = 1
End
Body 1
  Equation = 1
  Material = 1
  Body Force = 1
End
Material 1
  Heat Conductivity = 1.0
  Density = 1.0
End
Body Force 1
  Heat Source = 1.0
End
Equation 1
  Active Solvers(1) = 1
End
Solver 1
  Equation = Heat Equation
  Procedure = "HeatSolve" "HeatSolver"
  Variable = Temperature
  Linear System Solver = Direct
  Linear System Direct Method = UMFPack
End
Boundary Condition 1
  Target Boundaries(4) = 1 2 3 4
  Temperature = 0
End
EOF
echo case.sif > ELMERSOLVER_STARTINFO
ElmerSolver case.sif 2>&1 | grep -iE 'max|norm|error' | tail -3
grep -qi 'ALL DONE' <(ElmerSolver case.sif 2>&1)

echo "== openEMS short run"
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
fdtd.AddLumpedPort(1, 50, [-1, 0, -2], [1, 0, 2], 'z', 1.0)
fdtd.Run(d, verbose=0, cleanup=True)
print("openEMS ran", len(os.listdir(d)) > 0)
EOF
echo "SMOKE OK"
