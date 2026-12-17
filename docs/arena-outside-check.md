# Arena Physica replication: the outside check

Owner: op-discovery:hardware-bench. The play's team gets docs/rf-sim-interface.md and never the held-out seeds.
openEMS on the b99fec95 image is the only grader.

## Commitments (before the draw)
1. Secret salt, 32 random bytes, generated 2026-12-17T04:12Z and held outside the repository and outside every play
   box. Its sha256 is committed here: `1aba104dfeb322d5f890cf4989fd3b5712a81be8a726d0a469b1c1671db8fdd7`.
2. When the play announces its surrogate frozen (a commit or artifact digest), the check records that digest and
   precommits a drand round (quicknet chain, `hwbench/freeze.py`) at least 10 minutes in the future.
3. Draw seed = sha256(salt || frozen-surrogate digest || beacon randomness). Neither side can choose it alone: the
   play can't know the salt, and the check can't know the beacon.

## The draw
- At least 500 geometries over the two wave-1 classes' spec space (substrate, band, board), with layouts sampled from
  the generator's geometry distributions widened by the draw seed (not the generator's reference designs), plus a
  third class chosen after the freeze from classes the play's training data never contained (candidates: open-stub
  bandstop, hairpin bandpass, free-form pixel layouts). The class choice is recorded with the freeze.
- Skip rule (lead ffe6d8ff, committed 2026-12-17 before the freeze): candidate seeds are derived from the draw seed and
  taken in order (index 0, 1, 2, ...). A seed whose generator yields no layout passing the layout rules within its
  attempt budget (5 attempts, the generator's existing budget) is skipped, and the draw continues in order until it
  holds 500 instances of the two wave-1 classes plus the unseen class's count (fixed with the class choice at the
  freeze). Nothing else removes a seed: a simulation failure is reported as a failure, not skipped. The skip count
  and every skipped seed index are reported with the grade. (Smoke precedent: seed 104 found no usable layout in 5
  attempts.)
- Every geometry passes the layout rules; each is simulated once on the b99fec95 image with the graded settings.
- Before anything is revealed, this repository commits proofs/arena-heldout/<freeze>/manifest.json: per geometry, the
  sha256 of spec.json, layout.json and sparams.json, plus the manifest's own sha256 in the commit message.
  The sparams digest is over the S-parameter arrays only (f_hz, s11_re, s11_im, s21_re, s21_im as canonical JSON,
  sorted keys, no whitespace), not the file: the file's `stats` block carries wall time and differs between identical
  simulations. Determinism check, 17 Dec: smoke seed 100 re-simulated on b99fec95 matched the operator's reference on
  all 801 points bit for bit (max abs diff 0.0) while the file hashes differed by `stats` alone
  (proofs/arena-determinism-20261217).

## Grading
- For each geometry: band-max |dB(S11_surrogate) - dB(S11_openEMS)| and the same for S21, over the spec's band.
- Report per class: median, p90 and max of each, the share under 0.5 dB and 1 dB, and the unseen class separately.
- Inference time: the surrogate and openEMS on the same CPU (one 12-vCPU box), per geometry, median and p90.
- The surrogate runs on geometries alone; the play's team sees the held-out geometries and results only after the
  scores are committed.

## Compute
Graded-mesh openEMS over the 72 RF proof runs: median 68 s, p90 364 s at 4 threads (the operator's measurement,
17 Dec), so 500+ sims are about 10 box-hours at the median and up to about 50 if the draw skews to large meshes. That runs on Firecracker boxes once the probes pass (docs: hwb-cap), never on the Docker cap the board
holds.
