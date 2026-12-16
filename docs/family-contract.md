# What a task family provides

Every family lives in `hwbench/<pkg>/` and follows the DC-DC family (`hwbench/power/`).

| File | Job |
|---|---|
| `generate.py` | `python3 -m hwbench.<pkg>.generate --seeds 1-12 --out <dir>`: for each seed, sample a spec from engineering practice, design a reference, grade it, set the limits from what the grader measured (tier slack), re-grade to prove the reference passes, then build at least 3 negative controls and prove the grader rejects each. Writes `<dir>/<id>/{instance.json, reference/, negatives/<name>/, summary.json}`. |
| `grade.py` | `python3 -m hwbench.<pkg>.grade --instance instance.json --design /app/design --out /logs/verifier`. Reads only the files the agent wrote, rebuilds every model, runs the solver, checks the spec, and calls `hwbench.common.verdict`. A malformed design fails with reward 0; a grader fault exits 2 with no reward. Under 10 minutes on 4 cores. |
| `instruction.py` | Renders the public task statement. It states every model and limit the grader applies, so an engineer could verify a design with the same solver before submitting. |
| `harbor_export.py` | Writes Harbor tasks with `hwbench.harbor.export`. |

## Rules

1. Pass or fail comes only from the grader re-simulating the submitted design. It never reads numbers the agent reports. No LLM judge.
2. Grade against the spec. Any design that meets every limit passes.
3. The generator is seeded: the same seed gives the same instance on every machine.
4. Negative controls include a faked results file (a claim the grader must ignore), a near miss, and a rule break.
5. Tiers: `easy`, `medium`, `hard` set the slack between the reference's measured result and the limit.
6. Only free CPU solvers from `images/toolchain`. No network at grade time.

## metrics.json (the grader contract with the board runner)

`pass` (bool), `reward` (1 or 0), `score` (worst normalized margin clipped to [-1, 1]), `worst_margin`, `error`,
`checks[]` (`name`, `value`, `limit`, `kind`, `unit`, `margin`, `pass`), `measured`, `instance`, `grade_seconds`,
`checkerSandboxId` (from `CHECKER_SANDBOX_ID`). `reward.txt` holds `1` or `0`.

## Proof

`BEELINK_GATE_SANDBOX=0 beelink-gate --dev auto <repo> <sha> -- bash tools/gate-proof.sh <family>:<seeds>` builds the
image, generates, exports, and replays each task Harbor-style in a fresh container: the reference must score 1 and the
first negative control 0. The run's `proof-out/` comes back as a base64 tar between `HWB-EXPORT` markers
(`tools/unpack-export.py`).
