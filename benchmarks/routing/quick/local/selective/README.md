# Selective cloud fallback for Q1

The [API](../../../../../backend/app/services/assistant_ambient.py) uses the
**confidence ≥ 0.99** policy for phone predictions. The API no longer runs the local model. Active timers bypass local inference.
See [Quick routing](../../../../../docs/quick-tracking.md#quick-routing) for eligibility and recovery.

## Protocol

Run the [targeted local ensemble](../targeted/README.md) first on each message. Accept its highest-scoring owner, including clarification, if its calibrated score meets the cutoff. Otherwise use the same Snap 1.3 result as the cloud-only reference, asking for clarification only if Snap predicts tracking below 0.80 confidence or predicts clarification directly. The fallback decision can see only the local probability vector. No second interpretation, retrieval, active timer, save or change to the application.

Select on 300 development messages. Compare maximum probability, top-two probability difference, and one minus entropy normalized by log(13). Try cutoffs 0.00 to 0.99 by 0.01, plus 0.995 and 0.999 and the cloud-only endpoint. Keep policies matching or exceeding Snap's correct count without introducing a new incorrect destination, even when Snap would ask. Minimize cloud calls, then maximize correct answers, then prefer confidence, margin and normalized entropy in that order. Report the confidence-only curve including fixed 0.90, 0.95 and 0.99 checks. The selection constraint applies on development and must be checked again on other data.

Freeze before scoring the earlier 200 and 120, or collecting the cloud reference for the [100-message challenge](../targeted/challenge.psv). The first 320 are regressions used in local model design. The challenge was scored locally before this experiment. Its cloud outputs are new. All are synthetic, with no independent human adjudication. Report per-set accuracy, wrong destinations, false tracking, questions, calls, and paired differences from always using Snap. Estimate sequential warm routing time on the challenge only.

## Results · 23 December 2026

**Advance the 0.95 probability margin and the stricter 0.99 confidence rule to independent evaluation.** The [development selection](selection.json) uses the local model's two highest calibrated probabilities. If their difference is at least 0.95, keep the local answer. For example, 0.98 versus 0.02 stays local, while 0.96 versus 0.04 goes to Snap. SubQ's probabilities are unavailable when making that decision. The three-head model uses temperature 1.68950549. Its earlier global clarification cutoff is disabled.

The selected rule used 106 cloud requests in development, got 288/300 right and introduced no new wrong destination relative to Snap. We froze it before collecting the [100 challenge responses](snap.jsonl). It introduced one new wrong destination on the challenge, so the development constraint did **not** fully transfer.

| Policy on 420 non-development examples | Cloud calls | Calls avoided | Correct | Wrong destinations | Unnecessary questions | Incorrectly sent to tracking | New wrong destinations vs Snap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Local winner | 0 | 100% | 383 (91.2%) | 33 | 4 | 5 | 33 |
| Confidence ≥ 0.90 | 120 | 71.4% | 405 (96.4%) | 5 | 10 | 0 | 4 |
| Confidence ≥ 0.95 | 150 | 64.3% | 406 (96.7%) | 3 | 11 | 0 | 2 |
| **Margin ≥ 0.95** | **175** | **58.3%** | **406 (96.7%)** | **2** | **12** | **0** | **1** |
| Confidence ≥ 0.99 | 252 | 40.0% | 401 (95.5%) | 2 | 17 | 0 | 0 |
| Always Snap with tracking gate | 420 | 0% | 396 (94.3%) | 4 | 20 | 2 | 0 |

In the earlier Linux Docker experiment, the same graph plus recorded Snap answers reproduced
all 720 final destinations from the 0.99 policy. Seven inputs crossed the cutoff
differently on Linux and macOS. The image used 253 Snap calls on the 420 evaluation
examples, with the same 401 correct. This replay measures the policy on synthetic
messages without running timers. It does not predict the live fallback rate.

Wrong destinations exclude unnecessary questions. A new wrong destination means the hybrid chose an incorrect non-clarification answer different from Snap's answer on that input. This includes replacing one wrong destination with another. A correct clarification counts as correct. The margin rule asked 56 questions overall versus 62 for Snap. It improved 11 answers and lost one. The stricter rule gained five and lost none, at the cost of 77 additional calls versus the margin rule. Its zero observed regressions do not establish a zero error rate.

| Split | Local correct | Snap correct | Margin correct | Calls | Accuracy difference vs Snap, paired 95% interval |
| --- | ---: | ---: | ---: | ---: | ---: |
| Earlier 200 | 183 | 192 | 194 | 76 | +1.0 pp [0, +2.5] |
| Previous 120 | 112 | 110 | 115 | 55 | +4.2 pp [+0.8, +8.3] |
| Challenge 100 | 88 | 94 | 97 | 44 | +3.0 pp [−1, +8] |

The bootstrap resamples 40 five-message families for the earlier 200 and individual messages elsewhere, 10,000 draws per split. Correlated synthetic examples and earlier exposure limit generalization. The challenge interval includes parity. The combined counts describe these examples only. A single cloud sample per input omits response variance.

### What changed

- On “Only for the next forty minutes” and “Seven until half past”, local asked for clarification while Snap chose tracking. The hybrid also avoided unnecessary questions on five Task requests.
- “Log my printmaking session from midday to 1 pm” went to Day locally with a margin of 0.968. Snap correctly chose tracking. The other wrong destination came from Snap on “What time is my first meeting tomorrow?”, which it sent to recurring work.
- The hybrid kept 53 of 76 Habit requests local and got all 76 correct. It kept 37 of 81 tracking requests local and got 75 correct overall, versus 76 for Snap. Five tracking requests received a question. These include all three previously disputed labels, where the margin rule deferred to Snap. Allowing clarification on those three would improve both scores equally.
- This is an owner decision only. A correct owner can still need more details before saving.

### Time and cost

For the 100 challenge inputs, we timed one serial SubQ request per message from this Mac with the backend's existing HTTP client, including connection setup. All 100 returned valid answers. The estimate adds the previously measured warm local median of 15.29 ms to each request, then adds that message's measured cloud time only for a fallback. Each fallback therefore pays for both steps. The 720 exported ONNX decisions and margin checks matched the archived local logits in a separate CPU replay.

| Challenge Q1 time | Mean | Median | p95 |
| --- | ---: | ---: | ---: |
| Measured cloud only | 400 ms | 393 ms | 477 ms |
| Estimated margin ≥ 0.95 | 192 ms | 15 ms | 458 ms |
| Estimated confidence ≥ 0.99 | 235 ms | 382 ms | 458 ms |

The median changes sharply because the margin rule keeps 56 of 100 requests local, while the confidence rule keeps 45. The slowest requests still depend on the network. These estimates omit model cold start (about 199 ms), device differences, failures, active-timer requests, messages over 22 content tokens and downstream work. Avoided calls measure Q1 request volume only. No production cost or end-to-end speedup is inferred.

## Replay

From `backend/`, run `uv run --extra dev --extra eval python -m scripts.quick_selective` for an offline JSON report. Use `--select` to repeat only the development search. Run `uv run --extra dev --extra eval python -m pytest -q tests/test_quick_selective.py` for the focused tests.

Explicit `--live` collects missing challenge responses in `artifacts/q1-selective/snap.jsonl` with up to 100 paid SubQ calls. It sends synthetic text, Quick origin and empty references with `store=false`. To replay that file, pass `--answers ../artifacts/q1-selective/snap.jsonl`. The archived challenge response SHA-256 is `c48d5ec8e97695936aa6b53b3fe4634b47866542a1efa5802bee858f9355d3f7`.
