# Hardware bench

Hardware design tasks for AI agents. The agent designs a power converter, the converter on its circuit board, a cooling frame or an RF filter. A physics simulator then re-runs the design and checks it against the spec.

Wave 1 has 49 tasks in 4 families. Grading uses free, CPU-only solvers (ngspice, Elmer FEM, gmsh, openEMS) and no LLM judge.

## Why benchmark an agent here

Code benchmarks ask whether a program passes its tests. Hardware asks whether a physical design works, and only physics can answer that.

- **The simulator grades, not the agent.** The grader rebuilds every model from the files the agent wrote and simulates them again. It never reads a number the agent reports, and every task carries a negative control with a faked results file that the grader must fail.
- **The spec decides.** Any design that meets every limit passes. There is no reference answer to recall, so the bench rewards engineering.
- **Every task is proven before an agent sees it.** In a fresh sandbox, its reference design replays with reward 1, and its negative controls replay with reward 0: a faked result, a near miss and a rule break. The receipts are in [`proofs/`](proofs/).
- **Grades are deterministic.** The same design gets the same margin on any machine. RF runs a fixed timestep count, so machine load cannot move a result ([method](docs/method.md#grading-is-deterministic)).
- **The agent works the way an engineer does.** The task statement gives every model and limit the grader applies, and the agent has the same solvers in its sandbox. It picks parts, simulates, reads the margins, fixes the worst one and repeats.
- **Fresh tasks are cheap.** Generators are seeded. For a held-out evaluation, [`hwbench/freeze.py`](hwbench/freeze.py) commits the evaluation config first, then draws seeds from a public drand beacon round that did not exist at the freeze. Anyone can recompute the seeds; nobody could know them in advance.

## Why it is hard

A DC-DC task grades 23 checks at once, among them:
- output ripple and regulation;
- load-step undershoot and overshoot, and settling time;
- loop phase and gain margin;
- efficiency and FET junction temperatures;
- inductor flux, height and temperature rise;
- capacitor ripple-current and voltage ratings;
- board footprint.

Fixing one check usually breaks another. The converter → board family adds copper cost, efficiency with copper losses, and the temperature of a nearby microcontroller pad from an Elmer model of the board.

In the first 285 graded wave-1 designs, every one of the 126 failing DC-DC and converter → board designs failed the same check. That check is loop phase margin, the stability margin of the converter's feedback loop. The spec asks for at least 45°, and the hard-tier references reach 51–52°. Compensating a control loop is a skill power engineers learn on the bench. In the calibration probes, both frontier agents' hard designs reached only 13–31°.

## Tasks

| Family | The agent designs | Solver | Tasks |
|---|---|---|---|
| DC-DC ([`hwbench/power`](hwbench/power)) | a buck converter: parts from a catalog and its compensation network | ngspice | 13 |
| Converter → board ([`hwbench/chain`](hwbench/chain)) | that converter placed on a board, with copper and thermal limits | ngspice + Elmer | 12 |
| Thermal ([`hwbench/thermal`](hwbench/thermal)) | a conduction-cooled heat frame outline under connector, keepout and mass limits | gmsh + Elmer | 12 |
| RF ([`hwbench/rf`](hwbench/rf)) | a microstrip filter layout under insertion-loss, return-loss and passivity limits | openEMS (FDTD) | 12 |

Tiers (easy, medium, hard) set the slack between the reference design's measured result and the limit. The frozen task sets, with their toolchain image digests, are [`board/wave1b-20261216T114115Z`](board/wave1b-20261216T114115Z) and [`board/wave1c-rf-20261216T150845Z`](board/wave1c-rf-20261216T150845Z).

## Results (wave 1, December 2026)

Each attempt gives one agent one task in a 12-CPU, 32 GB sandbox, with a 60-minute cap (90 minutes for converter → board and RF). The plan was three repetitions per task and setup, and coverage is uneven (see below). Only `/app/design` is copied into a fresh, offline grading box. Attempts lost to infrastructure faults are excluded, and cost is at API list prices.

| Setup | Passed | 95% CI | Median time | Cost per attempt |
|---|---|---|---|---|
| Codex CLI · GPT-6.3 Astra | 87/133 (65%) | 57–73% | 4.4 min | $0.89 |
| Claude Code · Opus 5.5 | 55/84 (65%) | 55–75% | 9.7 min | $1.18 |
| Claude Code under Braid, Tangle's agent wrapper · Opus 5.5 | 49/83 (59%) | 48–69% | 10.1 min | $1.25 |
| Designer + checker graph, up to 3 rounds · Opus 5.5 | 36/68 (53%) | 41–64% | 17.8 min | $2.02 |

Thermal and RF are saturated: every setup passed every graded thermal and RF attempt. The signal is in the two power families.

| Setup | DC-DC | Converter → board | Both |
|---|---|---|---|
| Codex CLI · GPT-6.3 Astra | 15/39 | 14/36 | **29/75 (39%)** |
| Claude Code · Opus 5.5 | 5/15 | 9/28 | **14/43 (33%)** |
| Claude Code under Braid · Opus 5.5 | 3/15 | 6/28 | **9/43 (21%)** |
| Designer + checker graph · Opus 5.5 | 10/23 | 7/26 | **17/49 (35%)** |

```mermaid
xychart-beta
    title "Pass rate on DC-DC + converter → board (%)"
    x-axis ["Codex · GPT-6.3 Astra", "Claude Code · Opus 5.5", "Braid · Opus 5.5", "Designer + checker · Opus 5.5"]
    y-axis "passed (%)" 0 --> 100
    bar [39, 33, 21, 35]
```

What the matched attempts show, counting only the attempts both setups ran:
- **Codex matched Claude Code for less.** Over 84 shared attempts, Codex passed 56 and Claude Code 55. Codex cost $70 against $99, with a median time of 3.9 against 9.7 minutes.
- **A second agent that re-simulates did not help.** Over 55 shared attempts, the designer + checker graph passed 31 and Claude Code alone 30. The graph cost 1.5× as much and took 1.5× as long. Its checker ran the same simulator the designer already had, so it added no new information.
- **Coverage is uneven.** Codex ran 133 graded attempts and the others 68–84. Outside Codex, RF has only 2–5 attempts per setup. Compare setups on shared attempts.

## Where it saturates

Pass/fail saturates as soon as an agent clears every limit, as thermal and RF did. The thermal re-tier is recorded in [method](docs/method.md#calibration-before-any-board-cell): Codex then passed all 4 hard thermal tasks at 2% headroom over an optimized reference. [`docs/v2-design.md`](docs/v2-design.md) specifies the scoring that replaces pass/fail:
- the gap to the best known design, or the Pareto hypervolume when there are several objectives;
- feasibility required across temperature, input and component-tolerance corners;
- a Monte Carlo yield floor.

## Run it

```bash
# The solver image: ngspice, Elmer, gmsh, openEMS (CPU only)
docker build -t hwb-toolchain images/toolchain

# Generate 12 DC-DC tasks, each with a proven reference and negative controls
docker run --rm -v "$PWD:/w" -w /w hwb-toolchain \
  python3 -m hwbench.power.generate --seeds 1-12 --out build/dcdc

# Grade a design against one task
docker run --rm -v "$PWD:/w" -w /w hwb-toolchain \
  python3 -m hwbench.power.grade --instance build/dcdc/<task>/instance.json --design <design dir> --out out

# Export Harbor tasks to run any agent harness (https://harborframework.com)
python3 -m hwbench.power.harbor_export --built build/dcdc --out harbor/dcdc --image <toolchain image>
```

The other families use `hwbench.chain`, `hwbench.thermal` and `hwbench.rf` in place of `hwbench.power`. The grader writes `metrics.json`:
- `pass`;
- `score`, the worst normalized margin in [-1, 1];
- each check's value, limit and margin.

## Docs

- [Method](docs/method.md): how wave 1 was built, graded and calibrated, and its known limits.
- [Family contract](docs/family-contract.md): what a new task family must provide and prove.
- [v2 design](docs/v2-design.md): quality scoring, robustness corners and harder families.
