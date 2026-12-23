# Paired Q1 context study · development pilot

Would a little planner context improve Quick routing enough to justify collecting it? Run this as a separate experiment alongside the [500 message-only cases](README.md). Keep their labels, hashes and scores frozen. The [fixtures](context.csv) use provisional labels. See the [development pilot](#development-pilot) for recorded outputs. Production routing is unchanged.

## Hold the request fixed

The study contains 30 new utterance families, 18 development and 12 holdout. Within each of three strata use six development and four holdout families. Cover ambiguous completions, explicit tracking or Habit commands, and explicit Task or unrelated requests. Include non-reading topics and noisy everyday phrasing. Freeze every paraphrase and all its context variants in the same split. Check against training, earlier evaluations and the original 500 before admission. The examples below are public design examples and cannot enter holdout.

For each utterance, construct eight synthetic planner states like the ones below. Replay each state four times with the same text, model, instructions, choices and decoding settings. Only the visible fields change.

| Arm | Evidence visible to Q1 |
| --- | --- |
| M | Original Quick message, origin and empty references |
| A | M plus the current activity |
| H | A plus matching Habits and today's completion status |
| T | H plus matching Tasks and their status |

This gives 240 paired scenarios and 960 logical predictions for one utterance per family. Cache identical visible inputs per model and trial. Report unique requests separately. Shuffle opaque IDs and run each input without conversation history. Never pass the scenario name, family, hidden fields, target or later arm to a predictor. A gain from T over H measures Tasks *given* activity and Habits. To isolate Tasks alone, add a separate M plus Tasks arm in a follow-up.

## Example and proposed labels

Use “I finished reading” unchanged. Under the [message-only contract](../quick-owner.md), M prefers Habits. Keep a second, fixed target for each complete scenario across all four arms. This lets us measure whether revealing evidence improves a decision without moving the target between arms.

| Current activity | Reading Habit | Reading Task | Proposed full-state owner | Reason |
| --- | --- | --- | --- | --- |
| Reading | None | None | continue | A matching running timer makes stopping it plausible. |
| None | Open | None | habits | One outstanding completion matches the report. |
| None | None | Open | battle_plan | A lone incomplete Task may be the intended completion. |
| None | Done | None | habits | The user may be repeating a completion. The Habit handler can check for a no-op. |
| Reading | Open | None | clarify | Stopping time and checking off a Habit have different effects. |
| None | Open | Open | clarify | Either record could be completed. |
| Cooking | Done | Open | battle_plan | Only the Task is outstanding. Do not stop an unrelated timer. |
| None | None | None | clarify | No match explains what to complete. Do not invent a record. |

These are candidate interpretations. Even a unique match cannot establish what the speaker meant. Have two reviewers label the complete scenarios independently before seeing predictions. Record the intended operation and rationale. Adjudicate disagreements, report agreement and keep unresolved cases separate from the primary score. Use clarification when distinct actions remain plausible. Accept alternative destinations only for the same effect. Keep explicit intent stable across competing contexts, for example “Stop timing reading” still belongs to tracking and “Tick reading” to Habits even with a matching Task. Q1 never authorizes a mutation.

## Evidence and missing data

Use a small synthetic snapshot. Omit unavailable fields. An explicit null activity means known idle. An empty list means a complete lookup found no relevant candidates. A stale or incomplete cache cannot establish absence. In the retrieval experiment identify incomplete lookups separately and do not convert errors to empty lists. Include nonmatching active timers, duplicate names and already completed records as controls. Never expose a computed intent or a preselected winning record.

Example T input fields beyond the existing Quick state

```json
{
  "current_activity": {"label": "Cooking"},
  "habits": [{"label": "Reading", "completed_today": true}],
  "tasks": [{"label": "Reading", "completed": false}]
}
```

**Oracle pass.** Supply human-selected matching candidates directly. This measures the potential value of perfect retrieval. Compare to M on the same scenarios. The M prediction is shared across indistinguishable inputs. A miss against hidden context does not invalidate the original message-only label.

**Retrieval pass.** Replay the same synthetic planners using only locally available timer state and cached Habit and Task records, with distractors. Cap lists at three per type and report truncation. Use the same matcher across models. Measure candidate precision, recall, missing or stale data, lookup and serialization time, payload size, and end-to-end latency including cold starts. Report the gap from oracle performance. Keep network lookups out of this experiment.

## Model compatibility and scoring

The [production Q1 request](../../../backend/app/services/assistant_ambient.py#L155) only passes message, Quick origin and empty references. SubQ can be tested with added state in a benchmark adapter. The S23 v4 owner encoder consumes a single message. Its unchanged prediction is a context-blind control. Serializing context into text changes its input distribution. Report that as a separate exploratory variant and evaluate a context-trained encoder separately, using disjoint training families. Do not interpret an unchanged v4 result as evidence against context.

The [paired scorer](../../../backend/scripts/quick_context.py) handles one trial per file, with one utterance per family, eight scenarios and four arms. The [existing scorer](../../../backend/scripts/quick_owner_benchmark.py) hashes only the message and cannot distinguish these rows. Collapse identical visible inputs for inference and join the outputs back to the full scenario matrix for scoring.

Report raw, gated and effective routes as in the Q1 contract. For each arm transition and M versus T, count corrected and newly wrong decisions, confident wrong routes, clarification rate and lost explicit intents. Break out one-match, conflict, no-match and completed-record cases. Weight families equally and resample whole families for paired uncertainty intervals. Do not treat repeated messages as independent observations. Keep the original 500-case accuracy separate.

Use development results to choose the smallest field set that improves ambiguous requests without increasing confident errors on explicit commands. Freeze the choice and latency budget before holdout. If only oracle performance improves, investigate retrieval before adding context to production.

## Development pilot

23 December 2026. Local host CPU, v4 INT8, ONNX Runtime 1.23.2, four intra-op threads. Each column below uses the same 144 scenario targets (18 families × 8). There are only 18 distinct utterances. The 12 holdout families were checked structurally but never sent to the model. Full-state labels are hypotheses from the table above, pending independent review. Explicit controls keep the same target across states. The pilot measures sensitivity to text formatting and context on an unchanged model trained on messages alone.

| Visible evidence | Raw correct | Correct after fallback | Confident errors | Raw correct on explicit controls |
| --- | ---: | ---: | ---: | ---: |
| Message | 74 | 75 | 54 | 64/96 |
| Add activity | 76 | 63 | 51 | 67/96 |
| Add oracle Habits | 56 | 57 | 73 | 44/96 |
| Add oracle Tasks | 40 | 42 | 72 | 31/96 |

Appending all three fields corrected two raw predictions and broke 36, including 33 explicit controls. The raw change was −23.6 percentage points (family bootstrap interval −43.1 to −7.6, 1,000 draws). Even perfect candidate retrieval did not rescue this encoding. Keep the v4 input message-only. Test a context-trained model or structured-state adapter separately before deciding whether context is useful. The [blind control](context-results/blind-pred.jsonl) kept all predictions unchanged across arms.

[Oracle predictions](context-results/oracle-pred.jsonl) covered 324 distinct states. [Retrieval predictions](context-results/retrieval-pred.jsonl) covered 316. The synthetic matcher requires every label word in the utterance, caps each list at three and uses distractors. It missed the Plant care alias and included an overlapping Practice label. Across 288 lookups, 136 of 152 returned candidates were relevant out of 144 targets (89.5% precision, 94.4% recall). Full-context raw and effective counts matched the oracle totals. This is a tiny in-memory simulation. Stale snapshots, duplicates and truncation are unit-tested controls, outside the scored matrix. No production retrieval or end-to-end device latency was measured.

The [host adapter](context_v4.py) appends readable fields with separators. Median host tokenization and inference was about 16 ms per distinct serialized input in each run. Loading took 216–223 ms. The longest input used 32 of 64 tensor positions. Some exceeded the 24-token limit used in the original short-input experiment. Model input length and format are confounders. With the original v4 graph, weights and tokenizer, replay on 1.32.0 agreed with 24/32 archived S23 owner choices. The pinned 1.23.2 replay matched 32/32 with maximum absolute confidence difference below 0.000001. Only the latter runtime contributed to this report.

## Reproduce offline

From `backend/`, run the following for one trial. Export contains only a state and its opaque ID. Provide one prediction per ID with choice and confidence. A null choice and confidence records an abstention. The scorer checks the ID set and expands predictions back to paired scenarios. The stats include aggregate serialization time and bytes by arm, plus synthetic candidate lookup metrics in retrieval mode.

```sh
q=../benchmarks/routing/quick
.venv/bin/python -m pytest -q tests/test_quick_context.py
for mode in oracle retrieval; do
  .venv/bin/python -m scripts.quick_context --mode "$mode" --predictions "$q/context-results/$mode-pred.jsonl"
done
.venv/bin/python -m scripts.quick_context --predictions "$q/context-results/blind-pred.jsonl"
```

To run fresh host inference, set V4 to the local directory containing shared-int8.onnx, shared-int8.data, shared-int8.json and shared-tokenizer.json. Use the original S23 export. The following requires cached Python dependencies. Change mode to retrieval to run the lexical matcher. Add --blind to the adapter for the message-only control. Reserve --split holdout on both exporter and scorer for a frozen candidate.

```sh
mode=oracle
.venv/bin/python -m scripts.quick_context --mode "$mode" > /tmp/quick-states.jsonl
uv run --offline --no-project --python 3.12 --with onnxruntime==1.23.2 --with tokenizers python "$q/context_v4.py" "$V4" < /tmp/quick-states.jsonl > /tmp/quick-answers.jsonl
.venv/bin/python -m scripts.quick_context --mode "$mode" --predictions /tmp/quick-answers.jsonl
```
