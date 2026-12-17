# Hardware Bench

Hardware Bench tests whether AI agents can do real hardware engineering. An agent designs a power converter, places it on a board, cools a module or shapes an RF filter. A physics simulator then re-runs the design and checks it against the spec.

49 tasks in 4 families. Free CPU solvers (ngspice, Elmer, gmsh, openEMS). No LLM judge.

## Leaderboard (wave 1)

| Agent | Model | Power tasks | All tasks | Cost / attempt | Median time |
|---|---|---|---|---|---|
| Codex CLI | GPT-6.3 Astra | **39%** (29/75) | 65% | $0.89 | 4.4 min |
| Designer + checker graph | Opus 5.5 | 35% (17/49) | 53% | $2.02 | 17.8 min |
| Claude Code | Opus 5.5 | 33% (14/43) | 65% | $1.18 | 9.7 min |
| Claude Code under Braid | Opus 5.5 | 21% (9/43) | 59% | $1.25 | 10.1 min |

Power tasks are the DC-DC and converter → board families. Thermal and RF are saturated: every agent passed all of them. Confidence intervals, per-family counts and matched comparisons are in [docs/results.md](docs/results.md).

## Why Hardware Bench

|  | Typical agent benchmark | Hardware Bench |
|---|---|---|
| Grader | unit tests or an LLM judge | a physics simulator re-runs the design |
| Correct answer | one expected output | any design that meets every limit in the spec |
| Headroom | saturating | the best agent passes 39% of power tasks |
| Contamination | fixed public set | seeded generators; held-out seeds drawn after a freeze from a public drand beacon |

In the first 285 graded designs, every failed power design failed on loop phase margin, the stability margin of the converter's feedback loop. Compensating that loop is a skill power engineers learn on the bench.

## Tasks

| Family | The agent designs | Solver |
|---|---|---|
| DC-DC | a buck converter from a parts catalog, graded on 23 checks (ripple, transients, loop margins, efficiency, temperatures, size) | ngspice |
| Converter → board | that converter on a board, adding copper cost and the temperature of a nearby microcontroller | ngspice + Elmer |
| Thermal | a conduction-cooled heat frame under connector, keepout and mass limits | gmsh + Elmer |
| RF | a microstrip filter under insertion-loss, return-loss and passivity limits | openEMS |

Each task includes:
- an instruction stating every model and limit the grader applies;
- a sandbox with the same solvers;
- a grader that re-simulates only the files the agent wrote;
- a reference design proven to pass, and negative controls proven to fail: a faked result, a near miss and a rule break ([`proofs/`](proofs/)).

## Try it

Here is the hard DC-DC task at seed 13 (board task dcdc-013). In calibration, Codex reached 13° of phase margin and Claude Code 20°, against a spec of 45°.

```bash
docker build -t hwb images/toolchain
docker run --rm -v "$PWD:/w" -w /w hwb python3 -m hwbench.power.generate --seeds 13 --out build
docker run --rm -v "$PWD:/w" -w /w hwb python3 -m hwbench.power.grade \
  --instance build/dcdc-013/instance.json --design <your design dir> --out out
```

`out/metrics.json` reports pass, the worst normalized margin and every check. `hwbench.power.harbor_export` renders the task statement and packages each task for [Harbor](https://harborframework.com), so any agent harness can run it. The other families work the same way through `hwbench.chain`, `hwbench.thermal` and `hwbench.rf`.

## Learn more

- [Results](docs/results.md): the wave-1 board in full.
- [Method](docs/method.md): how tasks are generated, proven, graded and calibrated.
- [Family contract](docs/family-contract.md): how to add a family.
- [v2 design](docs/v2-design.md): scoring design quality instead of pass/fail.
