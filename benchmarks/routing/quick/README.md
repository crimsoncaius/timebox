# Quick Assistant owner benchmark

The [local model study](local/README.md) compares a new TS-Ettin classifier with SubQ on 120 fresh messages and revisits three disputed tracking examples.

Use the [Q1 contract](../quick-owner.md) to compare the first model decision after navigation shortcuts. Each case supplies a message from Quick with empty references. No timer state, saved records or follow-up context is available. A correct owner does not imply a correct save.

The [current activity evaluation](candidates/README.md) supersedes the broader pilot for candidate selection. The [paired context study](context-study.md) proposes a separate evaluation for current activity, Habit and Task evidence. It does not change these splits or their labels.

See the [holdout results](fallback/holdout.md) and [development comparison](fallback/README.md) for the effect of changing the confidence gate and using all 13 probabilities.

## Frozen evaluation sets

[Development](development.jsonl) contains 300 messages in 60 families. [Holdout](holdout.jsonl) contains 200 in 40 different families. Each family has five hand-written English examples. The last number in an ID identifies an example within its family. The boundary families vary the operation around a shared topic. Their 50 cases are counted once, separately from the ordinary examples.

| Sampling group | Development | Holdout |
| --- | ---: | ---: |
| Activity tracking | 60 | 40 |
| Habit tracking | 65 | 35 |
| Tasks | 25 | 15 |
| Day | 25 | 15 |
| Other seven specialists | 35 | 35 |
| General Assistant | 30 | 20 |
| Clarification | 30 | 20 |
| Boundary comparisons | 30 | 20 |

All 13 preferred owners occur in each split. Two saved Task scheduling requests allow Day as an alternative. Other uncertain messages use the clarification and completion conventions in the contract. In particular, ongoing activity reports such as “I'm coding now” imply tracking in Quick. A label describes where to interpret a message, without granting authority to write.

These are synthetic challenges. The group proportions do not estimate usage. Five examples in a family are correlated. Some owners have only five holdout examples. Inspect errors and per-owner counts before drawing conclusions from small percentage changes. There has been no independent human adjudication.

Tune against development only. Freeze the model, prompt, mapping and cutoff before scoring holdout. Keep both splits out of training and check new training artifacts for overlap. Keep the 32 previously inspected S23 cases separate as regressions. Record the dataset SHA-256 with each experiment. The original digests are

- Development `fcfd9c4820c498401412ef1fa458a0cc667be941e949d5644abfb61222c1ad75`
- Holdout `6f2a43daa9ebbe32a0c4c62f09ce4033baa566c87f17c97657dbf87a23f33bfb`

## Export and grade offline

Run from `backend/`. No credentials, inference or provider charges are involved.

```sh
.venv/bin/python -m pytest -q tests/test_quick_owner_benchmark.py tests/test_routing_benchmark.py
.venv/bin/python -m scripts.quick_owner_benchmark > /tmp/quick-inputs.jsonl
.venv/bin/python -m scripts.quick_owner_benchmark --predictions /tmp/quick-predictions.jsonl
```

The export contains only an opaque ID and message in hash order. Pass only the message to the local encoder. For Snap, use the same [Quick owner state and criteria](../../../backend/app/services/assistant_ambient.py#L174) as production. Generate the predictions file separately, using one JSON object per exported ID with fields `id`, `choice` (existing owner code) and `confidence` (number from 0 to 1). Use null choice and confidence for unavailable answers. Add `--split holdout` to both export and score for a frozen evaluation.

The [scorer](../../../backend/scripts/quick_owner_benchmark.py) rejects incomplete or duplicate ID sets. It reports preferred accuracy, raw accuracy including acceptable routes, a preferred-by-predicted confusion matrix, coverage and errors at 0.80, and effective accuracy after fallback to `continue`. Invalid predictions count as raw misses. Accepted and effective scores allow declared alternatives. The scripted tests inject expected answers into the production router to detect shortcut collisions and invalid paths. They do not measure prediction accuracy.

## Training audit · S23 v4, 22 December 2026

The source artifacts live in the separate `t3/on-device-decision-models` checkout. To reproduce from this repository root, supply that checkout with its original local artifacts.

```sh
PYTHONPATH=backend backend/.venv/bin/python benchmarks/routing/quick/audit.py /path/to/on-device-decision-models
```

[The audit](audit.py) verifies the bytes of `artifacts/routing-v4/train.json` against SHA-256 `bdb8dface5bed7ccd1ea5abd7e25c2d76446158293d84bee477ec94a45df18a0` from `benchmarks/results/2026-12-22-s23/routing-v4/method.md`. The trainer uses the third field as a validation flag and ignores absent labels for each head. Of 8,609 training and 945 validation rows, only 5,476 and 603 respectively supervise Q1. The v4 contrast additions supervise stay and destination. Those examples can affect the shared encoder but supply no direct owner targets.

| Owner | Training | Validation |
| --- | ---: | ---: |
| continue | 358 | 45 |
| habits | 2,059 | 230 |
| clarify | 11 | 1 |
| internal | 157 | 15 |
| day | 212 | 24 |
| battle_plan | 340 | 26 |
| chronicle | 384 | 42 |
| trends | 312 | 35 |
| recurring | 324 | 41 |
| goals | 382 | 43 |
| task_types | 313 | 33 |
| settings | 319 | 27 |
| change_history | 305 | 41 |

### Findings and repair order

1. **Day operations are missing from the Day label.** Every Day row in both splits has the companion navigation label. In the source checkout, `benchmarks/routing/finetune/multitask_data.py` assigns non-navigation Day requests from the imported page examples to `continue`. The audit flags 150 of 358 training examples by template prefix, including schedule questions, block edits and recording corrections. “Move the Study block to 3 pm” belongs to Day. Review the flagged templates individually before regenerating. Preserve single starts, switches, stops and backfills. The 150 are review candidates, not a measured error count.
2. **Clarification has almost no supervision.** All 11 training examples are single names. The single validation example cannot establish calibration. Add diverse unresolved references, fragments and missing operations alongside matched examples where the owner is clear but a detail is missing.
3. **Habits dominate.** They account for 37.6% of owner training rows. Fourteen “Edit my … routine” examples target Habits despite the Recurring specialist owning routine setup. Correct those templates and pair Habit completions with elapsed time, Task completion and series edits. Include general requests beyond cross-domain combinations and navigation.
4. **Recheck the distribution after shortcut removal.** There are 1,168 owner training examples labeled navigate by the companion head. The production Quick shortcut matcher bypasses 241 of those and 19 validation examples. Keep the remaining 927 navigation training inputs eligible for Q1. Evaluate the regenerated head on development before changing the confidence gate or adding speculative execution.

No normalized train/validation overlap or conflicting owner labels were found. The new suites have zero normalized exact matches against each other, the entire v4 corpus, S23 diverse and contrast assets, raw-seven inputs and the two existing routing datasets. Normalization case-folds and extracts word tokens. No development/holdout pair reached 0.55 word-set Jaccard similarity. This check cannot exclude semantic paraphrases or overlap with unexamined corpora. The findings describe the supervision available to v4 and do not prove what caused an individual prediction.
