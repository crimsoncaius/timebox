# Quick owner candidates · 23 December 2026

Development pilot only. Keep both holdouts sealed. The [previous study](../context-study.md) is historical. The only additional field here is a running activity label. No Habit or Task lookup, lists or retrieval enter this experiment.

## Common results

The [300 development messages](../development.jsonl) have no timer attached. Both local candidates use the same message classifier in that condition. Raw matches allow the alternatives in the contract. Effective matches apply the production confidence cutoff of 0.80 and send every rejection to activity tracking. A confident error is a wrong accepted classification.

| Candidate and predictions | Raw | Accepted | Confident errors | Correct via fallback | Effective |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Original v4 control](v4.jsonl) | 184 | 239 | 75 | 15 | 179 |
| [New message classifier](local.jsonl) | 213 | 211 | 39 | 31 | 203 |
| [New classifier with timer adjustment](timer.jsonl) | 213 | 211 | 39 | 31 | 203 |
| [SubQ Snap 1.3 with experimental instructions](snap.jsonl) | 260 | 205 | 5 | 3 | 203 |

Snap made 200 correct accepted decisions versus 172 for the retrained model. The apparent tie depends on 31 correct local fallback guesses versus three for Snap. On the same saved predictions a 0.60 cutoff yields 219 effective Snap matches with nine accepted errors and 209 local matches with 65 accepted errors. Changing a threshold trades off coverage and erroneous actions. Do not choose a production cutoff from this study.

## Paired current activity results

Each of the [18 development utterances](../context.csv) appears idle, with a related timer, and with an unrelated Driving timer. Idle omits the field entirely and doubles as the blind prediction for that same message in both active scenarios. The other states add only a current_activity object with a label. Compare predictions against the same scenario target when hiding and revealing that field. Each of the six ambiguous completions provisionally maps to Habits when idle or unrelated and to stopping time when related. The twelve explicit controls retain their stated intent. A related activity can therefore be misleading. These are hypothetical user intentions, without independent adjudication.

| Raw correct out of 18 | Idle | Related hidden → visible | Unrelated hidden → visible |
| --- | ---: | ---: | ---: |
| Original v4 | 13 | 8 → 8 | 13 → 13 |
| New message classifier | 14 | 9 → 9 | 14 → 14 |
| New classifier with timer adjustment | 14 | 9 → 13 | 14 → 14 |
| Snap | 11 | 17 → 17 | 11 → 13 |

For related timers, the local adjustment fixed five predictions and lost one. It switched “Check off herbal tea for today” from Habits to tracking. Three of six ambiguous requests improved. The Plant care timer did not match “I'm done watering the plants” lexically. After fallback, local related correctness moved from 10 to 13 and Snap from 15 to 13. Snap chose tracking for all six ambiguous utterances even when idle. Its high related score alone gives no evidence of useful disambiguation. Unrelated timers used just one distractor, so this does not establish robustness to other timer labels.

## Method and limitations

- The [collector and scorer](../../../../backend/scripts/quick_candidates.py) used 354 unique synthetic inputs. One Snap call per input, concurrency four, identical criteria and timer-aware instructions across paired conditions. This is a new prompt, so comparisons to historical production Snap results confound dataset and instructions.
- The [training script](../train_owner.py) used cached v4 TS-Ettin layer 18 outputs, mean pooling and a new 13-class head. The prefix stayed frozen. It reassigned the audit's 150 scheduling, query and edit template matches to Day and 14 routine edits to Recurring, then added synthetic coverage. Treat those labels as experimental. Training used 5,830 distinct texts. The encoder cut, architecture and data all changed from v4. The gain cannot be attributed to corrected labels alone.
- A second learned linear adjustment trained on 336 matched examples, including explicit controls. Only word overlap with a running timer enables it. No match gives exactly the message model. Neither head has independent temperature calibration. No production model was replaced.
- Host CPU median time was about 15 ms for the combined local forward pass and 16 ms for v4. The two local candidates share the same measurement. Snap median was 396 ms including provider network time. Device startup, client networking and the rest of the tracking pipeline are excluded. No inference ran on holdout messages.

## Replay

From backend, run offline with no weights or credentials.

```sh
for model in v4 local timer snap; do
  .venv/bin/python -m scripts.quick_candidates --score "../benchmarks/routing/quick/candidates/$model.jsonl"
done
.venv/bin/python -m pytest -q tests/test_quick_candidates.py
```

To regenerate, run `.venv/bin/python -m scripts.quick_candidates` in backend to export the inputs. Adding `--live` makes up to 354 billable SubQ calls with resume by prompt signature and state ID. Use an empty artifacts/q1-candidates directory for an independent run. From the repository root, point V4 at the original routing-v4 artifact directory containing train.json, shared.npz, shared-tokenizer.json, shared-int8.json, shared-int8.onnx, shared-int8.data and ts150-prefix.onnx.

```sh
out=artifacts/q1-candidates
q=benchmarks/routing/quick
uv run --offline --no-project --python 3.12 --with torch==2.15.0 --with tokenizers --with onnxruntime==1.23.2 python "$q/train_owner.py" "$V4" "$out"
python3 -c 'import json,sys
for k,v in json.load(open(sys.argv[1])).items(): print(json.dumps(dict(id=k,state=v)))' "$out/inputs.json" |
  uv run --offline --no-project --python 3.12 --with tokenizers --with onnxruntime==1.23.2 python "$q/context_v4.py" "$V4" --blind > "$out/v4.jsonl"
```

The output directory holds the trained heads and fresh predictions. Score predictions by file path. Never send request IDs or owner labels as model inputs.
