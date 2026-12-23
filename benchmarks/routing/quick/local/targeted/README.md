# Targeted Q1 training and calibration

See the [selective fallback follow-up](../selective/README.md) for the later cloud comparison on these same messages.

## Protocol

Keep the message-only TS-Ettin encoder and the token head. Train with the original settings for seeds 17, 29 and 53. Report seed 29 against the previous seed 29 to isolate the data change. Use the mean logits of all three new heads as the candidate, with one shared encoder pass. No selection on test scores.

Fit one positive temperature by minimizing multiclass log loss on 300 development examples using the preferred owner. Report confidence quality on separate examples. Keep explicit clarification predictions. Choose a single cutoff for other predictions to match the number of questions asked by the archived Snap tracking-only 0.80 policy on development. Freeze before scoring. Also show a batch-only matched question count for diagnosis.

The earlier 200 and 120 informed training design and are regression checks. Use a new synthetic challenge to check transfer, with no cloud calls. Keep the original owner contract. No live requests, tracker or app changes.

## Decision

The retrained three-head model advanced to [selective cloud fallback](../selective/README.md). The data and averaging together helped. Temperature scaling improved confidence estimates on two of the three evaluation sets. Using a fixed cutoff across owners cost too many correct first choices for an accuracy-first objective.

## Training

The [new templates](train.txt) produced 1,071 additional distinct examples, bringing the total to 10,527. Of those additions, 410 require clarification, 132 cover tracking and 122 cover Habit checks. They contrast bare fragments with complete requests, ticks with recurring definitions, timer commands with plan changes, and tracking with Focus settings and failed saves. Training excludes normalized matches to evaluation messages. The data are synthetic and share vocabulary and intent patterns with evaluation.

Each model sees only the message, with no active timer, user history or saved records. Each head projects tokens before max and mean pooling. All three heads share the same frozen encoder. The candidate averages their 13 logits before softmax. Seed 29 is the previously selected single head. The [new single-head development counts](development.json) were 270, 262 and 271. Seed 29 lost nine development hits, so the effect varies by seed.

| Correct first choices | Development 300 | Earlier 200 | Previous 120 | New 100 |
| --- | ---: | ---: | ---: | ---: |
| Original seed 29 | 271 | 174 | 106 | 77 |
| Targeted seed 29 | 262 | 177 | 102 | 82 |
| Original three heads | 271 | 176 | 107 | 79 |
| Targeted three heads | 275 | 183 | 112 | 88 |

The [100 new messages](challenge.psv) were written after training examples were fixed and before scoring. They deliberately emphasize the target errors, with 19 tracking, 20 Habit and 15 clarification cases. The original single head identified 14, 16 and 7 respectively. The targeted three heads identified 17, 18 and 13. Two explicit past intervals went to Day. “Actually I meant Saturday not Sunday” went to Habits with calibrated confidence 0.935. No incorrect destination was tracking on these 100. On the earlier 320 the candidate still missed eight of 62 tracking requests, compared with four for the old single head.

These English messages were authored and labeled in this study without independent review. Neither the challenge nor the older sets estimate real traffic. The new set has no Snap answers. All scoring measures Q1 ownership under the [existing contract](../../../quick-owner.md), without evaluating whether a handler should save or ask for more detail.

## Calibration and routing

Divide logits by **1.68950549** before softmax. This preserves the top owner. Development fitting minimizes log loss by searching inverse temperature between 0.05 and 5. Confidence metrics use the preferred owner. Routing scores accept listed alternatives. Expected calibration error (ECE) uses ten equal-width confidence bins. All metrics below are lower-is-better.

| Candidate | Log loss before → after | Multiclass Brier before → after | ECE before → after |
| --- | ---: | ---: | ---: |
| Earlier 200 | 0.284 → 0.248 | 0.135 → 0.129 | 4.8% → 2.5% |
| Previous 120 | 0.164 → 0.201 | 0.084 → 0.095 | 2.0% → 6.0% |
| New 100 | 0.565 → 0.419 | 0.206 → 0.194 | 10.1% → 6.7% |

Snap's tracking-only 0.80 policy asked 54 questions on development. Matching this count produced a calibrated global cutoff of **0.62620306**, or 0.79739344 before scaling. Ask when clarification wins or the winning confidence is below the cutoff. The historical tracking-only 0.80 checks and unscaled control are additional diagnostics.

| New 100, targeted three heads | Correct | Wrong destination | Extra questions | All questions |
| --- | ---: | ---: | ---: | ---: |
| Winner alone | 88 | 12 | 0 | 13 |
| Global cutoff before scaling | 82 | 9 | 9 | 22 |
| Global cutoff after scaling | 83 | 9 | 8 | 21 |
| Tracking-only 0.80 after scaling | 83 | 12 | 5 | 18 |

The global cutoff caught three errors, all on requests with a valid destination. It also diverted five correct answers to clarification. That means eight unnecessary questions overall. The two ambiguous messages sent to specific owners remained above the cutoff. Calibration itself saved one question compared with the unscaled global cutoff.

### Comparison with archived Snap responses

| Earlier 320 combined | Correct | Wrong destination | All questions |
| --- | ---: | ---: | ---: |
| Old seed 29 at matched count | 271 | 26 | 45 |
| Original three heads at matched count | 275 | 23 | 45 |
| Targeted three heads at matched count | 289 | 14 | 45 |
| Targeted three heads with fixed calibrated cutoff | 280 | 9 | 59 |
| Snap tracking-only 0.80 | 302 | 2 | 45 |

The matched count is an offline diagnostic. It ranks non-clarification winners within each set by calibrated confidence to reach Snap's 28 and 17 total questions. It uses no test labels to choose a cutoff. This comparison requires a batch and cannot predict a live question rate. If clarification winners alone exceed the budget the scorer preserves them and reports the actual count. The single frozen cutoff asks 14 more questions than Snap. These regression results leave a gap even after targeting the known error patterns.

## Export and reproduction

The [ONNX check](export.json) verified the calibrated probability vectors within tolerance, all 720 winners and all 720 cutoff decisions. The local bundle includes one encoder, three heads, temperature scaling, tokenizer, labels and a separate experimental policy file. No action is executed. Host CPU timing on this Mac with four intra-op threads measured 15.3 ms warm median and 16.2 ms p95 including tokenization. The 22-content-token limit remains. Mobile and end-to-end latency are untested.

Replay from `backend/` with `uv run --extra dev --extra eval python -m scripts.quick_calibration`. It consumes [archived logits](logits.jsonl) in sorted owner-code order and previous Snap responses. No model dependencies, credentials or new paid calls are needed for replay. The script validates frozen data hashes. The challenge SHA-256 is `e468ec25f09d6307051f14c8d8cd6f2cb72de35866ddb3e5c7823ef11d981c8e` and the training JSON SHA-256 is `d9126da6d5db11568220eca55eadcfd8ff80ba64d33dcf467356cecf27e335cd`.

To rebuild, first complete the [original local setup](../README.md#reproduce) from the repository root. Keep its shell function and variables, base training cache and three checkpoints. The following commands write local artifacts only.

```sh
B=artifacts/q1-targeted
run_local_owner "$Q/targeted_train.py" "$D" "$A" "$B"
(cd backend && uv run --extra dev --extra eval python -m scripts.quick_calibration --export)
run_local_owner "$Q/targeted_predict.py" "$D" "$A" "$B"
(cd backend && uv run --extra dev --extra eval python -m scripts.quick_calibration --answers "../$B") > "$B/report.json"
run_local_owner "$Q/targeted_export.py" "$D" "$B"
```
