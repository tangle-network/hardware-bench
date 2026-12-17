# Hardware bench v2: design

Goal (lead, 17 Dec): a suite that survives the next 5 frontier releases. Wave 1 keeps running to completion and is
not changed by this plan. This document replaces `docs/wave2-design.md` as the target.

## What wave 1 says about headroom (raw grader outputs, 17 Dec 00:40Z, 285 graded designs)

| Family | Designs | What fails | What binds when designs pass |
|---|---|---|---|
| DC-DC | 90 | loop phase margin, on all 54 failing designs | footprint, inductor height, efficiency |
| Converter-board | 109 | loop phase margin, on all 72 failing designs | inductor height, copper cost |
| RF | 16 | nothing | passivity bound (12 of 16; one design at 1.052, a solver-artifact candidate) |
| Thermal | 70 | nothing | frame mass, on all 70 |

Every wave-1 failure is one skill: compensating a converter loop. Pass/fail on slack around a reference saturates
as soon as an agent clears every limit (RF, thermal). v2 therefore changes two things at once:
- Score how good a design is, not whether it clears a bar.
- Make feasibility robust: across PVT corners and component tolerance, not just the nominal case.

## Scoring

- Feasibility gate. A design must pass every check at every PVT corner (input range, load range, -40/25/125 C
  ambient, component tolerances at their datasheet extremes), and reach a Monte Carlo yield floor (500 samples of
  component tolerance, default floor 95%, as in GLOVA, arXiv 2505.11208). An infeasible design scores 0.
- Quality. Single-objective tasks use the primal gap to the best known design (FrontierCO, arXiv 2505.16952).
  Multi-objective tasks (efficiency, volume, BOM cost) use the hypervolume of the agent's submitted Pareto set
  against a fixed reference point (arXiv 2005.00515).
- Gap closed per task = (Q_agent - Q_baseline) / (Q_best - Q_baseline), clipped to [0, 1].
  - Q_baseline: a human-designed vendor reference design (TI or ADI application note or EVM) where one exists for
    the spec, else the textbook design the wave-1 generators already build.
  - Q_best: the best known design.
- Board metric: mean gap closed over tasks, with a task-cluster bootstrap interval, plus pass^1 of the feasibility
  gate. Best known designs improve whenever anyone, agent or search, beats them, and every improvement is logged
  with its source.

## Best known designs

Computed per instance by classical search far beyond an agent's budget, in parallel `hwb-` Sandbox boxes, with
the budget recorded in the instance:
- power: NSGA-II over topology x parts x compensation. The search evaluates nominal plus corners; MC runs only on
  Pareto candidates. Budget target 20k evaluations per instance.
- RF inverse design: CMA-ES and density topology optimization on a pixel grid, at the graded mesh and fixed
  timestep count. Budget target 2k fixed-length openEMS runs per instance.
- thermal topology: SIMP with continuation, plus a CMA-ES polish of the binarized layout.
- Bayesian optimization where evaluations are slow (electro-thermal system jobs).

## Families, in build order

1. **Power design-space exploration** (first: the strongest headroom evidence). The agent picks the topology
   (synchronous buck, 2- or 3-phase interleaved buck, boost, 4-switch buck-boost), the parts from real catalogs
   with datasheet tolerances and temperature coefficients, and a Type II or III compensator. Graded across PVT
   corners plus MC yield, scored by hypervolume over efficiency, volume and BOM cost. It includes the
   electro-thermal loop: conduction and switching losses set junction temperature through the board's thermal
   resistance, Rds(on)(Tj) sets losses, iterated to a fixed point (arXiv 2311.07029). This extends the wave-1
   ngspice grader, which is already deterministic and proven.
2. **RF inverse design.** Free-form copper on a pixel grid (filters, couplers, matching networks), scored as the
   primal gap on a figure of merit, with strict passivity (<= 1.02), mesh-refinement and port-distance checks
   built in, because free-form copper invites solver artifacts.
3. **Thermal topology with structure and transient duty.** SIMP-scored inverse design with a first-mode frequency
   floor and pulsed power (Elmer transient), so cooling, mass and stiffness trade off.
4. **Electro-thermal system job.** Converter plus board: the power family's design placed on a board whose copper
   and vias the agent also designs, closed through the 3D Elmer model from wave 1's converter-board job.

## Held-out seeds

Each release draws a fresh private seed set with `hwbench/freeze.py`: a drand beacon after a precommitted freeze.
Generators stay private; only the dev seeds' tasks are ever shown to an optimizer.

## Projection to 5 releases

- For each vendor, run the pilot tasks on the last 3 generations we can run (Opus 4.8, 5, 5.5; GPT-5.6, 6, 6.3),
  same harness and limits.
- Fit logit(mean gap closed) against generation index per vendor by least squares, and bootstrap the fit over
  tasks.
- Report the generations until the fitted line reaches 0.9 gap closed, with its interval.
- Pass line: 5 or more for every vendor at the interval's lower end. Publish the fit, data and script in docs/.

## Outside checks (lead's pass lines)

1. Headroom pilot, run by applied-boards' runner: Codex + gpt-6.3-astra and Claude Code + Opus 5.5 on at least 8
   tasks per family. The best known design must beat every agent design on 80% or more of tasks, with mean gap
   closed of 0.5 or less.
2. Grader integrity, red-teamed by someone other than the author: 0 crafted exploit designs score above the best
   known design; re-grading is deterministic; mesh refinement moves margins by less than tier slack.
3. Saturation projection as above.
