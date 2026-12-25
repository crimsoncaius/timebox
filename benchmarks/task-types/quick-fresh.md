# Quick Tracking on 500 fresh requests

December 25, 2026 · [Paired runner](../../backend/scripts/quick_fresh.py) · [Prompts and decision rules](../../backend/scripts/quick_fast_path.py) · [Earlier comparison](quick-parallel.md)

**The single call is the better candidate for a trial.** It got 193 immediate decisions right with two mistakes. The parallel policy got 180 right with 18 mistakes. The single call still mistook a rename for a new activity. Test block names, edits and Task links more thoroughly before enabling automatic writes.

## Frozen design

The 500 new English examples use the same 43 saved paths. An author assigned the expected outcome and acceptable paths before either run. We checked for duplicates after case folding and stripping punctuation against the preceding 560 inputs, Quick routing development and holdout messages, the original private pilot and prior local study examples. We replaced overlaps before freezing. The [runner](../../backend/scripts/quick_fresh.py) pins the SHA-256 of the private snapshot. The categories are familiar and paraphrases can share concepts. These are authored labels for one catalog, without evidence of traffic frequency or confirmation by the planner owner.

| Expected behavior | Inputs |
| --- | ---: |
| Start now, one each of shorthand, fragment, conversational, explicit and contextual per category | 215 |
| Switch from a running activity | 25 |
| Stop a running timer | 25 |
| Defer because the catalog has no suitable type | 35 |
| Defer for explicit times, future or conditional intent, negation, edits, details, multiple requests, other domains, uncertainty or idle stops | 200 |

The labels assume shorthand describes a current activity. Overlapping routine categories and some ambiguous phrases have multiple acceptable answers. A correct immediate decision requires both the right action and, where applicable, a listed type. A deferral on a valid command loses coverage. A shortcut on a case marked for review is an error. We did not score a downstream Assistant response.

Both arms ran live on SubQ Snap 1.3 with three workers each, the same shuffled order, and 1.5 seconds per request. We fixed the [previously proposed thresholds](quick-parallel.md) before collecting outputs. No lexical checks or phone routing were used.

- **Single** asks for action, simple handling and type together. Action and simple handling must each reach 0.80. A start or switch also requires type confidence of at least 0.50.
- **Parallel** asks for action and simple handling together, with a separate simultaneous type call. Both action and simple handling must reach 0.70. It accepts any concrete type winner.
- Both require a running timer for a stop and a concrete category for a start or switch. Each sends the typed request and relevant timer context. Only the classification request receives the catalog in the parallel arm.

## Results after recovering failed requests

Each case has one valid result per arm. The first valid answer stands. Provider failures were rerun once at lower concurrency in separate logs. Raw inputs, predictions and individual labels stay outside Git.

| Outcome | Single | Parallel |
| --- | ---: | ---: |
| Correct starts / 215 | 150 | 140 |
| Correct switches / 25 | 21 | 15 |
| Correct stops / 25 | 22 | 25 |
| Correct immediate decisions / 265 eligible | 193 (72.8%) | 180 (67.9%) |
| Wrong type on an eligible command | 0 | 8 |
| Assigned a category on a no-match input / 35 | 1 | 8 |
| Acted on a request requiring full interpretation / 200 | 1 | 2 |
| All immediate decisions | 195 | 198 |
| Correct among immediate decisions | 99.0% | 90.9% |
| Deferred / 500 | 305 | 302 |

On 43 shorthand examples the single call was correct on 34 with no incorrect assignments. Parallel was correct on 29 with one wrong assignment. Parallel did better on longer contextual descriptions (28 versus 20 correct) and accepted all 25 stops. Both deferred all 20 attempts to stop an idle timer.

The two single-call errors were treating “Name this timer Stretching” as a new activity and giving a category to sewing a button back on. The parallel policy accepted a request to label a workout and a request to link a Task without handling the extra instructions. Neither design should execute those blindly. Some other misses depend on the author's interpretation, such as whether a conference counts as an event or a meeting.

**Matched-threshold diagnostic.** Replaying the single-call thresholds on the stored parallel outputs reduced its errors to two, with 147 correct immediate decisions. This separates the effect of stricter thresholds from the request shape. The two-error counts covered different cases. No threshold was fitted to this holdout.

## Reliability and latency

| First attempt, all 500 inputs | Single | Parallel |
| --- | ---: | ---: |
| Median / p95 wall time | 403 / 500 ms | 412 / 506 ms |
| Failed decisions, treated as deferrals | 12 | 13 |
| Correct / all immediate decisions | 190 / 192 | 176 / 193 |
| Incorrect immediate decisions | 2 | 17 |

Timing runs from dispatch through validation, waiting for both calls in the parallel arm. These figures include failed first attempts and exclude retries, audio, phone transit, fallback, persistence and UI. They measure the model step only. A burst of provider errors interrupted both arms. We resumed pending cases, then replaced the 25 failed decisions for the accuracy table only. The logs do not identify the underlying service error. All retries succeeded. A diagnostic single request outside the scored run confirmed service recovery. The first-pass design uses 500 versus 1,000 SubQ requests. Billable cost depends on provider pricing and usage.

## Reproduction

Run from `backend/`. Each private folder contains `frozen.json` with the paths and a shuffled array of rows (group, message, current path index or null, expected action, acceptable indices). The default command reads the logs offline. Each live command sends private data to SubQ. Live collection resumes missing rows and never overwrites first attempts. Use a new folder with only the original snapshot for another trial.

```sh
DIR=artifacts/task-types/quick-fresh
uv run --locked --extra dev python -m scripts.quick_fresh "$DIR" --live
uv run --locked --extra dev python -m scripts.quick_fresh "$DIR"
uv run --locked --extra dev python -m scripts.quick_fresh "$DIR" --live --retry-errors
uv run --locked --extra dev python -m scripts.quick_fresh "$DIR" --retry-errors
```
