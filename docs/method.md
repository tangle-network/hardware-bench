# Wave-1 method notes

How the wave-1 hardware board was built, graded and calibrated, and what it does not yet show. Each claim points to
a receipt in this repository; the full archives sit under `/mnt/traces/hardware-bench/` on drew-gtr-pro with sha256 sums.

## Task sets

| Set | Families | Tasks | Image | tasks.json sha256 |
|---|---|---|---|---|
| `board/wave1b-20261216T114115Z` | dcdc 13, converter-board 12, thermal 12 | 37 | `…@sha256:7efc5d72…eeb3` | `86b40f4c2ec2…4dd7e` |
| `board/wave1c-rf-20261216T150845Z` | rf 12 | 12 | `…@sha256:b99fec95…4957` | `0422411431a5…dcfa` |

`wave1b` supersedes `wave1` (`board/wave1-20261216T095052Z`): its dcdc and converter-board tasks are byte-identical
to wave1's, and only thermal changed (see Calibration). Both images carry the same 494 apt packages at the same
versions (identical `manifest.tsv`); b99fec95 adds openEMS v0.37.0-100-g6890c3a built from source.

Every task was exported by `tools/board-export.py` from a box proof, keeping it only if its reference replayed with
reward 1 and its negative with reward 0, and only if its `tests/` and `solution/` are byte-identical to that proof's
copy. Each family is exported with the code of the commit its proof ran.

## Proof venue

Each family was proved in a fresh Tangle Sandbox box made from its image by digest, the venue board cells use
(`tools/native-proof.sh`): generate, export, then replay each reference and one negative from scratch. Receipts:
`proofs/applied-boards-*`. Families and results:

| Family | Proof | References reward 1 | Negatives rejected |
|---|---|---|---|
| dcdc | `applied-boards-dcdc-chain-9d11032-20261216T092041Z` | 13/13 | 13/13 replay, all generator negatives |
| converter-board | same, plus `applied-boards-hwb-chain-more-20261216T094005Z` | 12/12 | all |
| thermal | `applied-boards-thermal-retier-b36360c-20261216T112346Z` | 12/12 | 12/12 replay, 72/72 generator |
| rf | `applied-boards-rf-0c6f799-20261216T130421Z` | 12/12 | 12/12 replay, 4-5 per seed generator |

## Grading is deterministic

The grader re-simulates the submitted design and never reads numbers the agent reports. Re-grading the same design
gives the same margin: the RF proof prints, per seed, the generator's margin beside a from-scratch replay's, and all
12 match (`determinism.txt`).

That needed one fix. openEMS checks its energy end criterion on a wall-clock schedule, so a run's length depended on
machine load: rf-005 stopped at 24064 timesteps with three seeds sharing the box and 23180 alone, and its margin
moved from 0.095943 to 0.09585. Every graded RF run is now a fixed timestep count N, set per instance at 1.5x the
reference's measured decay to 1e-5 (`instance.sim.max_timesteps`, end criterion 0). The task instruction states N; a
layout that rings longer is truncated.

## Calibration (before any board cell)

Rule (lead, 16 Dec): set difficulty from 6 hard probe cells, one hard task per family for Claude Code + Opus 5.5 and
Codex + gpt-6.3-astra; re-tier a family whose hard tier lands above 70% or below 10% for both.

| Probe | Opus 5.5 | Codex gpt-6.3-astra | Decision |
|---|---|---|---|
| thermal-009 (hard) | pass, margin 0.0017, 496 s | pass, margin 0.0065, 117 s | re-tier thermal |
| dcdc-013 (hard) | fail, phase margin 19.9 deg vs 45 | fail, 13.0 deg vs 45 | keep |
| chain-013 (hard) | fail, phase margin 31.4 deg vs 45 | fail, 28.1 deg vs 45 | keep |

Thermal headroom went from 0.35/0.15/0.05 to 0.15/0.05/0.02 (easy/medium/hard); the earlier thermal cells are
calibration runs, not board cells. dcdc and converter-board stayed: every failure was one check, loop phase margin,
the instruction states exactly how it is measured, and the hard references reach 51-52 deg.

## Cells

Each cell is one agent attempt (3 repetitions per task and setup, keyed by repetition index) on one task in a 12-CPU, 32 GB box from the task's image, with OMP_NUM_THREADS set to
the box's CPU quota and recorded per cell. The agent sees `/app` (spec, catalogs, instruction) and writes
`/app/design`; it never sees `tests/` or `solution/`. Only `/app/design` is copied into a fresh grading box with no
network. Caps: agent 3600 s (dcdc, thermal) or 5400 s (converter-board, rf); verifier 900 s (1200 s converter-board).

## Known limits

- Thermal is at ceiling for the top vendor. After the re-tier, Codex + gpt-6.3-astra passed all 12 thermal tasks
  in rep 0, including 4/4 hard at 2% headroom over the optimized reference, in 60-156 s each, with margins 0.003-0.013.
  The stated solver makes the problem easy to optimize, and headroom cannot go below the reference, so tier slack
  cannot fix it. Thermal stays in wave 1 as frozen; wave 2 redesigns it (coupled constraints, a non-convex layout).
- rf-003, rf-009 and rf-012 (lowpass) did not decay to 1e-5 within the 120k-step measurement cap, so they run at
  180k steps: deterministic, but not 1.5x a true decay.
- RF passivity (|S11|^2 + |S21|^2) is bounded at 1.10, not 1.05: the MSL port de-embedding error reached 1.082 in band
  on a rejected reference, and exported references reach 1.041. The bound catches unphysical gain, not small error.
- RF mesh sensitivity has not been measured.
- converter-board has no easy tier: at easy slack its thin-copper and FET-near-MCU negatives pass, so the generator
  discards those seeds.
- converter-board is harness-climb's reserved unseen family. The board runs its development seeds; those agent
  trajectories must stay out of harness-climb's optimizer. Held-out seeds are drawn only after harness-climb's freeze
  (`hwbench/freeze.py`).
