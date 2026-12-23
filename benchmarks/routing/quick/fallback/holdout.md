# Quick Q1 fallback holdout

## Frozen protocol

Run the experimental SubQ Snap 1.3 prompt and choice criteria from the [development comparison](README.md) once per unique visible state. Score the same distribution under three predetermined rules. Keep the winner, ask only for tracking winners below 0.80 confidence, or ask only for tracking winners whose top two probabilities differ by less than 0.70. At equality keep the winner. Include the current global 0.80 fallback to tracking as a reference with the same experimental prompt. No runner-up substitution, fitting or threshold sweep.

Primary measure is correct Q1 routes on the 200 [message-only cases](../holdout.jsonl) using the original allowed alternatives. Distinguish incorrect destinations from unnecessary clarification and report false tracking routes and missed tracking requests. Compare paired differences by resampling the 40 five-message families with replacement. Score the [12 timer families](../context.csv) separately under idle, related and unrelated conditions. Omit the activity when idle. Keep explicit intents fixed. Ambiguous completions provisionally target Habits unless the timer matches. No Habit or Task retrieval. These are synthetic routing labels, without end-to-end execution or independent adjudication.

## Results · 23 December 2026

**Prefer the tracking-only 0.80 confidence rule for a product trial.** When the winning choice is `continue` and confidence is below 0.80, ask for clarification. Otherwise keep the winner. The 0.70 probability gap produced identical decisions on all 236 inputs, so the confidence rule needs fewer response fields. This is evidence for the tested prompt and synthetic requests only.

| Policy | Correct / 200 | Wrong destinations | Unnecessary questions | Total questions | True tracking requests routed to tracking |
| --- | ---: | ---: | ---: | ---: | ---: |
| Keep winner | 187 (93.5%) | 9 | 4 | 16 | 42/42 |
| Tracking confidence < 0.80 | 192 (96%) | 0 | 8 | 28 | 39/42 |
| Tracking gap < 0.70 | 192 (96%) | 0 | 8 | 28 | 39/42 |
| Reference · global fallback to tracking | 145 (72.5%) | 55 | 0 | 2 | 42/42 |

Correct includes justified clarification. The two tracking gates each changed 12 winners to questions. Eight resolved previously missed clarification cases, including five from the same correction family. Three diverted genuine tracking commands. One replaced an incorrect tracking route with an unnecessary question for a planning request. Each gate gained 2.5 percentage points versus keeping the winner. A paired family bootstrap interval spans −2 to +9 points (95%, 10,000 draws, seed 42). The observed accuracy lead is uncertain.

The three missed tracking requests were “Leaving for the office now”, “Log 90s of planks” and “Did 600 seconds of breathing”. Other unnecessary questions affected one Habit correction, one Task undo and three Day requests. No action execution or downstream recovery was measured.

## Timer controls

| Timer state | Winner | Confidence | Gap | Reference |
| --- | ---: | ---: | ---: | ---: |
| Idle | 9/12 | 9/12 | 9/12 | 6/12 |
| Related | 12/12 | 12/12 | 12/12 | 9/12 |
| Unrelated | 9/12 | 9/12 | 9/12 | 7/12 |

All three candidates correctly routed the eight explicit controls in each condition. The remaining four utterances have provisional completion labels. Both tracking gates still sent “Boxing wrapped up” to tracking when idle and when driving. They also sent “I've completed proofreading” to tracking when idle. The six combined misses for the two gates consisted of three wrong routes and three unnecessary questions. These repeated measures are separate from the 200-message score.

## Reproduction

The [archive](holdout.jsonl) contains 236 validated answers and their 13 probabilities. The [runner](../../../../backend/scripts/quick_holdout.py) checks the input digests and prompt signature before replay. From backend run the following offline.

```sh
.venv/bin/python -m scripts.quick_holdout
.venv/bin/python -m pytest -q tests/test_quick_holdout.py tests/test_quick_fallback.py
```

Only `--live` requests paid inference, resuming in `artifacts/q1-candidates/holdout.jsonl` under the repository root. Use `--answers ../artifacts/q1-candidates/holdout.jsonl` to grade that file. The archive remains separate from the development sweep. Treat both splits as evaluated. Use fresh cases for future claims if tuning against these results.
