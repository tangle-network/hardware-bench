# Wave-1 results

Task sets [`board/wave1b-20261216T114115Z`](../board/wave1b-20261216T114115Z) (DC-DC, converter → board, thermal) and [`board/wave1c-rf-20261216T150845Z`](../board/wave1c-rf-20261216T150845Z) (RF), run 16–17 Dec 2026.

The plan was three repetitions per task and setup. Each attempt gives one agent one task in a 12-CPU, 32 GB sandbox, with a 60-minute cap (90 minutes for converter → board and RF). Only `/app/design` is copied into a fresh, offline grading box. Attempts lost to infrastructure faults are excluded, and cost is at API list prices.

## All graded attempts

| Setup | Passed | 95% Wilson CI | Median time | Cost per attempt |
|---|---|---|---|---|
| Codex CLI · GPT-6.3 Astra | 87/133 (65%) | 57–73% | 4.4 min | $0.89 |
| Claude Code · Opus 5.5 | 55/84 (65%) | 55–75% | 9.7 min | $1.18 |
| Claude Code under Braid (Tangle's agent wrapper) · Opus 5.5 | 49/83 (59%) | 48–69% | 10.1 min | $1.25 |
| Designer + checker graph, up to 3 rounds · Opus 5.5 | 36/68 (53%) | 41–64% | 17.8 min | $2.02 |

## By family

| Setup | DC-DC | Converter → board | Thermal | RF |
|---|---|---|---|---|
| Codex CLI · GPT-6.3 Astra | 15/39 | 14/36 | 36/36 | 22/22 |
| Claude Code · Opus 5.5 | 5/15 | 9/28 | 36/36 | 5/5 |
| Claude Code under Braid · Opus 5.5 | 3/15 | 6/28 | 36/36 | 4/4 |
| Designer + checker graph · Opus 5.5 | 10/23 | 7/26 | 17/17 | 2/2 |

Thermal and RF are saturated. In the first 285 graded designs, all 126 failing DC-DC and converter → board designs failed the same check: loop phase margin. The spec asks for at least 45°, and the hard references reach 51–52°.

## Matched attempts

Coverage is uneven: Codex has 133 graded attempts and the others 68–84. These comparisons count only the attempts both setups ran.

| Comparison | Shared attempts | Passed | Cost | Median time |
|---|---|---|---|---|
| Codex vs Claude Code | 84 | 56 vs 55 | $70 vs $99 | 3.9 vs 9.7 min |
| Braid vs Claude Code | 79 | 47 vs 52 | $91 vs $87 | 9.8 vs 9.5 min |
| Designer + checker vs Claude Code | 55 | 31 vs 30 | $108 vs $70 | 17.9 vs 11.7 min |

The designer + checker graph's checker re-ran the same simulator the designer already had, so it added no new information.
