# Two concurrent SubQ requests for Quick Tracking

December 25, 2026 · [Runner](../../backend/scripts/quick_fast_path.py) · [One-call control and fixtures](quick-fast-path.md)

**Splitting the requests improved Task Type classification and made the action decision more conservative.** The median cost in time was 16 ms across all 560 inputs. Each decision required two SubQ requests. A single request with a Task Type confidence cutoff also achieved three wrong immediate assignments on the 300 activity phrases.

## Method

The live run dispatched 560 pairs (1,120 requests) to SubQ Snap 1.3, with four workers and a 1.5-second timeout per request. We retained the initial four pairs and every failure. The two requests ran concurrently. We measured wall time from dispatch until both finished, even for a stop or deferral.

- The first call received the text and running timer, with the same action and handling questions as the one-call control. It saw no catalog.
- The second received the dedicated Task Type prompt, text, saved choices and a no-match option. As in Quick Tracking, an active timer adds its current type and a short reference instruction. This tests the two designs together. The state format also differs between designs.

We kept the original rule. Both action and simple handling must reach 0.80. Starts and switches require a concrete category. Stops require a running timer. An invalid pair defers the request. There was one provider failure on an activity phrase, retained as a deferral. No lexical matching, phone hint, planner write or audio was involved.

We reused the earlier measured one-call run and 402 current-pipeline controls. Differences in network conditions between runs can affect the timing comparison. Only fallback **projections** sum the new pair time and the earlier control time for the same deferred input. This assumes sequential fallback with no work reused. All other timing measurements below are observed.

## Actual response time

| Measure | Median | p95 |
| --- | ---: | ---: |
| Single combined call, earlier run | 398 ms | 454 ms |
| Action and handling alone, successful pairs | 400 ms | 547 ms |
| Task Type alone, successful pairs | 398 ms | 516 ms |
| Parallel wall time, all 560 pairs | 414 ms | 586 ms |

On the 84 phrases where the parallel candidate and the current pipeline both returned an immediate tracking action, the medians were 413 ms and 1,337 ms respectively. This subset excludes requests resolved by a clarification or handoff.

## What would be recorded

| Test | Single call | Parallel calls |
| --- | ---: | ---: |
| Correct type or explicit no match before filtering, 300 phrases | 280 | 293 |
| Immediate decisions, 300 phrases | 237 | 183 |
| Correct immediate decisions | 220 | 180 |
| Wrong immediate assignments | 17 | 3 |
| Correct among immediate assignments | 92.8% | 98.4% |
| Wrong immediate assignments on 21 no-match phrases | 11 | 1 |
| Correct immediate decisions, 34 simple timer commands | 30 | 29 |
| Incorrect shortcuts, 68 complex or invalid timer requests | 0 | 0 |
| Incorrect shortcuts, 158 non-tracking routing requests | 0 | 0 |

The parallel candidate correctly handled 20 starts or switches and nine stops in the 34-command set. Five deferred. The 226 negative examples establish observed behavior on this suite only. For the 300 authored activity phrases we assume intent to start now. The [original snapshot](samsung/README.md) measures categories for one catalog and contains few bare labels.

The earlier simulation predicted 223 correct decisions among 227 immediate assignments. It kept the combined request's action and handling outputs. With those questions isolated, 96 phrases failed the action or handling rule. A further 20 returned no match and one pair failed. Of 171 phrases accepted by both live designs, the parallel design fixed two errors and both got three wrong. Of the 66 accepted only by the combined call, 54 were correct and 12 wrong. The parallel design alone accepted 12 more, all correct.

## What happens after deferral

| Group | Current median | Projected parallel median / p95 | Correct including fallback |
| --- | ---: | ---: | ---: |
| 300 activity phrases | 414 ms | 470 / 1,569 ms | 195/300 |
| 34 simple timer commands | 1,345 ms | 417 / 1,994 ms | 32/34 |
| 68 complex or invalid requests | 1,244 ms | 1,676 / 2,314 ms | Only deferral evaluated |

The current median on all 300 includes 173 clarifications and 27 handoffs. The parallel policy would resolve 97 more phrases correctly than the current control, while increasing wrong assignments from two to four including fallback. Complex requests incur a median 416 ms before fallback. The three prior control errors on complex requests remain in the timing sample.

## Exploratory comparison at similar error counts

| Policy on 300 phrases | Correct immediately | Wrong immediately | Correct with fallback | Wrong with fallback |
| --- | ---: | ---: | ---: | ---: |
| Single, action and handling ≥0.80, type ≥0.50 | 190 | 3 | 211 | 4 |
| Parallel, action and handling ≥0.80 | 180 | 3 | 195 | 4 |
| Parallel, action and handling ≥0.70 | 193 | 3 | 205 | 4 |
| Parallel, action and handling ≥0.50 | 210 | 4 | 217 | 4 |

None of these four policies immediately acted on a negative probe. The last parallel policy also handled 31/34 simple commands correctly on the first pass. These settings were explored after seeing results. Before changing production, compare the single-call type cutoff and the parallel alternatives on fresh, independently labeled commands, especially shorthand, unmatched chores, timer references and overlapping intents.

See the [fresh 500-case comparison](quick-fresh.md) for a follow-up with both policies fixed in advance.

## Reproduce

From `backend/`, supply the original private snapshot. The first command uses paid SubQ. The second scores offline. A new output directory can run independently. To include fallback projections, use the directory holding the [previous run](quick-fast-path.md#reproduce)'s matching `config.json` and `current.jsonl`. The parallel run writes separate files and resumes missing cases. Keep all per-case logs outside version control.

```sh
DATA=artifacts/task-types/quick-embeddings/frozen.json
OUT=artifacts/task-types/quick-fast
uv run --locked --extra dev python -m scripts.quick_fast_path "$DATA" "$OUT" --parallel --live
uv run --locked --extra dev python -m scripts.quick_fast_path "$DATA" "$OUT" --parallel
```
