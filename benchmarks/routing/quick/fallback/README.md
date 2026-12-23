# Quick owner fallback evaluation

**Advance a tracking-specific clarification rule to a frozen comparison.** Keep the winning owner unless it is Quick Tracking and its probability leads the runner-up by less than 0.70. In that case, ask for clarification. Treat 0.70 as a development choice. Compare with a simpler 0.80 tracking-only confidence gate and the unmodified winner before deployment.

The [frozen holdout comparison](holdout.md) found identical decisions for the two tracking gates and favors the simpler confidence rule.

## Scope

This uses the [experimental timer-aware Snap instructions](../../../../backend/scripts/quick_candidates.py) and current fallback logic. The prompt differs from production. No model received holdout inputs. Of 354 synthetic development requests, 300 are the original message set. The remaining 54 are the same 18 messages with no timer, a related timer or an unrelated timer. No Habit or Task lookup is included.

The [Decisions API](https://docs.subq.ai/endpoints/decisions-api) returns a probability for each choice. The separate [archive](probabilities.jsonl) preserves all 13 probabilities per answer. One billable pass with storage disabled reproduced the exact choice and confidence of all 354 [earlier predictions](../candidates/snap.jsonl). Confidence can differ from the top probability. The gap uses the two largest probabilities from the same answer. Replaying any policy needs no further inference.

## Results on 300 messages

Correct includes appropriate clarification and declared acceptable alternatives. An extra question means the expected destination was known but Q1 asked for clarification. A wrong route means Q1 chose a non-clarification destination outside the accepted set. The three counts sum to 300. Wrong tracking is a subset of wrong routes. This measures dispatch only. A tracking interpreter can still decline or recover a request.

| Snap policy | Correct | Wrong routes | Extra questions | All questions | Wrong tracking |
| --- | ---: | ---: | ---: | ---: | ---: |
| Below 0.80 confidence → tracking (current rule) | 203 | 97 | 0 | 6 | 96 |
| Below 0.80 → Internal | 205 | 95 | 0 | 6 | 4 |
| Below 0.80 → clarify | 224 | 5 | 71 | 101 | 4 |
| Below 0.50 → clarify | 246 | 12 | 42 | 66 | 11 |
| Keep winner | 260 | 23 | 17 | 36 | 19 |
| Only tracking below 0.80 → clarify | 268 | 8 | 24 | 54 | 4 |
| Only tracking with clarification probability ≥ 0.10 → clarify | 269 | 8 | 23 | 54 | 4 |
| Only tracking with gap < 0.70 → clarify | 270 | 8 | 22 | 52 | 4 |
| Same gap rule plus specialist runner-up | 276 | 8 | 16 | 46 | 4 |

The current fallback preserves all 65 true tracking requests but sends 96 other inputs there. The gap rule preserves 64 of 65. It correctly requests clarification on 30 of 33 ambiguous inputs. It still misroutes “I meditated”, “Another five please”, “Finished” and “Just wrapped up” to tracking. The generic follow-up used by Quick may be less useful than a focused question. No user replies were evaluated.

The exploratory runner-up rule changes a winning clarification to the second choice only if that choice is a page specialist and the gap is at most 0.10. All six changes helped here, five involving Tasks and one Day. This rule was designed after looking at development errors. It can route ambiguous input to a specialist without resolving uncertainty. Keep it separate from the conservative candidate.

### How much do the probabilities add?

At exactly 18 additional questions among tracking winners (54 total), selecting the least confident cases gave 268 correct, ranking by smallest probability gap gave 270, and ranking by highest clarification probability gave 269. The gain was two cases. At eight additional questions the gap tied confidence at 265, and at 30 it tied at 263. These ranked budgets diagnose score quality and need a batch. They differ from the fixed 0.70 threshold above.

The larger benefit is avoiding a global override of low-confidence nontracking winners. For example, “Make a to-do for emailing Pat” picked Tasks with confidence about 0.30. The current rule redirects it to tracking. A global 0.80 clarification gate asks a needless question. A tracking-specific rule keeps Tasks.

### Thresholds by predicted owner

We also left out each of the 60 development families in turn, fit cutoffs on the other 59 and evaluated only the excluded family. The objective charges one unit for an extra question and 1, 2 or 5 for a wrong destination. These are sensitivity assumptions. At equal cost, global and per-owner confidence cutoffs gave 260 and 264 correct. At double cost, they gave 259 and 261 correct, with 20 and 6 wrong routes respectively. At five times the cost they gave 219 and 253 correct, with 11 and 1 wrong routes. Per-owner thresholds fall back to the global one below 15 training predictions. Ties prefer the lower cutoff. The search grid is in the [replay script](../../../../backend/scripts/quick_fallback.py).

### Timer and local controls

On the paired timer pilot the gap rule matched 11/18 idle, 17/18 related and 13/18 unrelated versus 9/18, 13/18 and 9/18 for the current rule. Keeping the winner had the same correct counts as the gap rule but more wrong routes. These small groups share utterances and use provisional targets.

For the retrained local candidate on the 300 messages, retaining the winner gave 213 correct and 87 wrong routes. A tracking-only confidence gate at 0.80 yielded 203 correct, 86 wrong routes and 11 extra questions. Global clarification at 0.80 yielded 187 correct, 39 wrong routes and 74 extra questions. Its saved predictions lack probabilities. The Snap gap results do not transfer automatically to the local classifier.

## Reproduce

From backend, use the archived distributions and [local predictions](../candidates/timer.jsonl). The report includes threshold sweeps, question budgets, per-family validation and the three timer conditions.

```sh
.venv/bin/python -m scripts.quick_fallback
.venv/bin/python -m pytest -q tests/test_quick_fallback.py
```

For a fresh billable run, use `.venv/bin/python -m scripts.quick_fallback --live`. This resumes by state ID and checks the prompt signature in `artifacts/q1-candidates/probabilities.jsonl` at the repository root. Score that file using `--snap ../artifacts/q1-candidates/probabilities.jsonl`. The archived data remain unchanged. No fallback was shipped and no production user data was used.
