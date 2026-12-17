# Wave-1 agent designs on the frozen DC-DC tasks

The 100 DC-DC attempts the wave-1 board graded (4 setups, tasks dcdc-001..014, as the board's runner kept them):
`<task>__<setup>__r<rep>/<attempt>/{candidate, grade.json}`. `candidate` is the agent's design directory as a gzipped
tar (`design/design.json`, `design/compensator.cir`); `grade.json` is the board's graded result, whose
`report["./verifier/metrics.json"]` is the grader's own output in the pinned toolchain. An attempt directory with two
subdirectories holds two graded submissions. Copied byte for byte on 2026-12-17 from the board run's export; the
agents' free-text replies are left out. `research/prototype/` reads them to ask how far the passing designs are from a
best-known design found by search.
