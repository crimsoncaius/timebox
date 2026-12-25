# Can Quick Tracking skip the Assistant?

December 25, 2026 · [Runner and prompts](../../backend/scripts/quick_fast_path.py) · Baseline `0f1fb6fe`

**A single SubQ request can shorten simple commands. Its category errors still matter.**
On the 98 activity phrases where both paths would track immediately, median decision time fell from 1,334 to 402 ms. Across the full 300 phrases, the proposed shortcut would assign 17 wrong categories. Eleven of those were activities with no matching type.

## What ran

We called SubQ Snap 1.3 once per input with three questions about the live action, whether all details can be handled immediately, and the saved Task Type. The shortcut requires both a track or stop decision and simple handling at 0.80 confidence or higher. A start or switch requires a concrete type. A stop requires a running timer. All other cases, including invalid responses, use the existing pipeline. This candidate runs before cloud routing, so an accepted decision skips both the owner and the Assistant.

The control ran [Quick interpretation](../../backend/app/services/quick_tracking.py) including production cloud routing, speculative gpt-6.1-terra interpretation, cancellation and the existing dedicated SubQ type selection. We supplied no phone prediction. We stopped at interpretation, before linking Tasks, checking the journal, confirming or saving. No personal planner was changed. The test excludes audio, phone networking, UI and sync. Three control calls failed validation on complex examples. We kept them and their elapsed times.

The 560 candidate calls and 402 paired control requests used four workers per arm and shuffled order. Both arms ran live. To avoid paying for the same fallback twice, the projected policy uses the measured candidate time on a shortcut and adds that case's observed control time on a deferral. This assumes sequential fallback. Future live integration could behave differently.

## Simple commands and deferrals

We used the [50 voice examples](../../docs/experiments/voice-benchmark.md) as text plus 52 synthetic probes. The nine-category voice catalog and timer state were supplied to both arms. For this test we treated self-corrections, naming, links, explicit timing, no running timer on stop, negations and compound requests as requiring the full pipeline. We also tested the 158 non-tracking messages from the [routing holdout](../routing/quick/holdout.jsonl) against the candidate alone using the 43-type catalog.

| Input | Fast decisions | Current median / p95 | Projected median / p95 |
| --- | ---: | ---: | ---: |
| 34 straightforward timer commands | 30 correct, 4 deferred | 1,345 / 1,670 ms | 391 / 1,953 ms |
| 68 cases requiring full interpretation | 0 of 68 | 1,244 / 1,891 ms | 1,652 / 2,284 ms |
| 158 other routing requests | 0 of 158 | — | — |

The shortcut got 21 starts or switches and nine stops right. Four deferrals included “I'm debugging Timebox” and “Stop coding and start running.” The combined policy would resolve 32/34 correctly including fallback, compared with 30/34 today. Errors on the remaining two were clarifications. The fast decision added a median 390 ms before fallback on complex cases. Zero observed erroneous shortcuts on 226 probes does not establish safety on real speech. This measures deferral, without grading how the downstream service finishes each complex request.

## The 300 activity phrases

The [frozen snapshot](samsung/README.md) contains authored activities from one catalog. We assume each phrase requests a start now, including terse descriptions. These labels originally tested classification only. Some phrases can reasonably trigger a clarification or a Habit handoff in an open-ended Assistant. This is a test of friction under the tracking-intent assumption.

Of the 300, the existing cloud route asked for clarification 173 times, handed off 27 and returned a live track decision 100 times. Of those 100, 98 matched the expected type or correctly used `unspecified`. Its overall median of 414 ms includes fast clarifications. The [previous 294/300](quick-tracking-cloud.md) scored the dedicated classifier directly with known tracking intent.

| Policy | Correct / fast decisions | Correct including fallback /300 | Wrong assignments including fallback | Projected median / p95 |
| --- | ---: | ---: | ---: | ---: |
| Combined call, action and handling ≥0.80 | 220/237 | 222 | 17 | 408 / 819 ms |
| Raise both to 0.99 | 60/61 | 122 | 3 | 802 / 1,845 ms |
| Also require type ≥0.50 at 0.80 | 190/193 | 211 | 4 | 419 / 1,664 ms |
| Also require type ≥0.70 at 0.80 | 145/145 | 185 | 2 | 731 / 1,759 ms |
| Also require type ≥0.83 at 0.80 | 110/110 | 166 | 2 | 779 / 1,795 ms |
| Replay with separate type prediction at 0.80 | 223/227 | 227 | 4 | 416 / 854 ms |

Unresolved requests earn no point. A saved category on a no-match example counts as a wrong assignment. The 0.80 candidate assigned a category on 11 of the 21 unmatched activities and got six of the matching activities wrong. Raising confidence on the action alone cannot reliably catch a wrong category.

The type cutoffs and separate-call replay are exploratory, selected after seeing errors. For the replay we substituted the archived dedicated SubQ predictions for the combined call's type answers and used the slower call time in each pair. The action and handling predictions still came from the three-question call. The [live parallel follow-up](quick-parallel.md) measures two simultaneous SubQ calls and checks how removing the type question affects the other predictions. The earlier call also had a different input shape and timeout. Validate the split design and cutoff on fresh commands with human-confirmed labels before enabling automatic writes. Include phone routing, names, overlapping activities and no-match inputs.

## Reproduce

From `backend/`, use the original private snapshot. The first command makes paid calls and transmits phrases and catalogs to SubQ and OpenAI. The second scores logged decisions offline. Omit `--separate` if the earlier cloud replay is unavailable. Use a fresh output directory for a new trial. Repeating a live command resumes missing rows and retains failures.

```sh
DATA=artifacts/task-types/quick-embeddings/frozen.json
OUT=artifacts/task-types/quick-fast
uv run --locked --extra dev python -m scripts.quick_fast_path "$DATA" "$OUT" --live
uv run --locked --extra dev python -m scripts.quick_fast_path "$DATA" "$OUT" --separate artifacts/task-types/cloud-300
```

Keep the private snapshot and logs outside version control. Set `--limit 5` on the live command to try a small subset. Offline scoring requires complete logs.
