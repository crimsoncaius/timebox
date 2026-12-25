# SubQ and the Quick Tracking specialist

December 25, 2026 · [Frozen 300-case dataset](samsung/README.md) · [Replay script](../../backend/scripts/quick_type_cloud.py)

**SubQ resolved ten more cases correctly and returned a decision about 968 ms sooner at the median.** Most of the difference came from completing the classification. The two systems made nearly the same number of wrong assignments.

| Measure | SubQ Snap 1.3 | Assistant gpt-6.1-terra |
| --- | ---: | ---: |
| Correct overall | 294/300 (98.0%) | 284/300 (94.7%) |
| Single target | 232/234 | 227/234 |
| Overlapping paths | 22/24 | 18/24 |
| Multiple acceptable answers | 20/21 | 19/21 |
| Explicit no match | 20/21 | 20/21 |
| Correct among assigned saved types | 274/280 (97.9%) | 264/271 (97.4%) |
| Wrong assignments | 6 | 7 |
| Unresolved | 0 | 9 |
| Median | 393 ms | 1,361 ms |
| p95 | 476 ms | 1,783 ms |

Both were correct on 281 cases, SubQ alone on 13, the Assistant alone on 3, and neither on 3. The Assistant asked eight questions and returned no change once. Five of the nine unresolved decisions were among the 24 overlapping paths. One Assistant case failed validation on the first attempt and succeeded on a separate retry. Its first-pass score was 283/300. The table uses completed responses and excludes the failed attempt from latency. SubQ completed all cases on the first pass.

## What the confidence threshold changes

At the [picker's 0.83 cutoff](../../backend/app/services/task_type_recommendation.py), SubQ selected **112 saved types, all correct**, covering 37.3% of all requests. Only one of those 112 cases had a different correctness outcome under the Assistant. SubQ also got 182 of the remaining 188 cases right, including the 20 correct no-match decisions.

Replaying a policy that uses those 112 selections and delegates the remaining 188 cases to the Assistant gives **285/300**, with seven wrong assignments and eight unresolved. This simulation measures decisions only. An actual fallback would also need to account for network latency. A low score alone was a poor reason to override SubQ here.

For clear activity starts, these results support trying SubQ as the primary type classifier. Keep separate checks for whether a start is intended and how to interpret the time. A follow-up should test those checks on confirmed voice commands including stops, corrections, historical entries and non-tracking requests before bypassing the specialist. This study changes no production routing.

## What we measured

Each model saw the same 300 phrases in their original wording and the same 43 saved paths in snapshot order. We verified the original SHA-256 before inference. We sent no labels, history, examples, category descriptions or current activity. We skipped routing, lexical matching, embeddings and writes.

- **SubQ Snap 1.3** received the [existing picker prompt](native-prompts.json) with the phrase in `name`, all paths as choices and a `none` option. We recorded the raw winner and confidence before applying the picker's threshold.
- **OpenAI gpt-6.1-terra** ran the [current Tracking Agent](../../backend/app/services/quick_tracking_interpretation.py) with its normal tool schema, action and time instructions, full catalog and `unspecified`. The reference clock was 15:00 on December 23 in Singapore. This measures the deployed prompt design alongside a dedicated classifier. The Assistant has more work and can reasonably ask a question.

On the 279 matchable phrases, a correct decision selects any of the predeclared acceptable paths. On the other 21 it explicitly selects `none` or tracks as `unspecified`. A clarification, handoff or no change leaves classification unresolved and earns no point. We report these separately from incorrect assignments.

Elapsed times include the client's network round trip, model response and result validation. We used four workers per service after three initial cases per service, which were retained once. Each service used its normal HTTP client. These times exclude speech recognition, routing, phone-to-server transit, journal writes and UI. A faster classification alone does not measure time saved starting a timer.

## Replay

From `backend/`, use the original private snapshot and the backend environment with SubQ and direct OpenAI configured. The live command sends the private phrases and paths to both paid providers. Keep inputs and logs in ignored storage. For a fresh comparison use a new output directory. Repeating the command resumes missing or failed cases. Use the same checkout when resuming.

```sh
DATA=artifacts/task-types/quick-embeddings/frozen.json
OUT=artifacts/task-types/cloud-300
uv run --locked --extra dev python -m scripts.quick_type_cloud "$DATA" "$OUT" --live
uv run --locked --extra dev python -m scripts.quick_type_cloud "$DATA" "$OUT"
```

The second command scores completed logs without provider calls. The per-case files contain indices, outcomes, confidence where available, timings and usage metadata. The authored examples cover one person's catalog and emphasize category breadth. They do not establish performance on fresh voice transcripts, new users, stop commands, corrections or explicit times.
