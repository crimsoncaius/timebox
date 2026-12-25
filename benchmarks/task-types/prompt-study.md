# TS-Ettin prompt study for Quick Tracking

## Results on the 150 evaluation cases

The configuration selected on development data improved from 73 to 115 correct answers over the direct-question reference. It corrected 53 misses and lost 11 previously correct answers. It scored 102 after reordering the options, changing 35 winning IDs. Richer choices with the direct question scored 117, a difference of only two cases from the selected version.

| Configuration | Median input tokens before padding | Right category /129 | Right no-match /21 | False no-match /129 | Total /150 | Top three /150 |
|---|---:|---:|---:|---:|---:|---:|
| Direct question, plain paths | 186 | 71 | 2 | 5 | 73 | 111 |
| No question, original longer fallback | 186 | 74 | 12 | 7 | 86 | 120 |
| Action and specificity instructions | 195 | 53 | 19 | 51 | 72 | 113 |
| Three examples per option | 736 | 107 | 10 | 2 | 117 | 137 |
| Four demonstrations in the prompt | 219 | 23 | 4 | 2 | 27 | 70 |
| Structured state | 197 | 52 | 17 | 40 | 69 | 104 |
| All four changes | 789 | 10 | 14 | 73 | 24 | 50 |
| Selected by search, examples per option without instructions | 726 | 102 | 13 | 2 | 115 | 138 |
| Same selection with shuffled options | 726 | 94 | 8 | 1 | 102 | 131 |
| Written definitions and direct question | 583 | 98 | 11 | 3 | 109 | 139 |
| Selected written definitions and short topic question | 580 | 94 | 20 | 12 | 114 | 137 |
| Same definition variant shuffled | 580 | 100 | 15 | 12 | 115 | 137 |
| No instruction, plain paths and short fallback | 176 | 72 | 0 | 0 | 72 | 107 |
| Short topic question and plain paths | 183 | 71 | 16 | 17 | 87 | 122 |

The strongest change held the question and state fixed and added representative activities to each criterion. It fixed 49 previous errors and introduced five. Removing instructions while keeping plain paths and the short fallback gave 72/150. Adding the examples to those paths gave 115/150. In contrast, the four demonstrations in the prompt led to 105 predictions for the first demonstrated category. This tests one demonstration set and order only.

The two searches each selected a configuration with 53/64 correct on development. The second used “What kind of activity is this?” and one natural-language definition per path. It recognized 20/21 unmatched inputs but declined 12 real matches. Its shuffled predictions changed on 28 cases. The primary winner scored 180/236 on the unused portion of the original 300, versus 136/236 for the direct-question reference and 139/236 for the previous control. Including the 64 selection examples yields 233/300, compared with the original 175 and 181. Use the separate 150 cases for comparison with the fitted classifier.

On the Galaxy S23 Ultra the direct question took 140 ms median and 145 ms p95. The primary winner took 693 ms median and 723 ms p95. All 300 phone predictions matched the host. Only these two configurations were timed on the phone. The [fitted local classifier](local/README.md) previously scored 136/150 and took 5.09 ms median across its 710-case phone run including tokenization. The timing methods differ, but the longer TS-Ettin input alone is already slower than the full fitted classifier.

## Design

We used the unmodified [TS-Ettin-150M INT8 choice model](native-choice.md#replay), ONNX Runtime 1.23.2, and all 43 saved paths plus one no-match option. Every prediction used one local forward pass. No training, lexical matching, shortlisting or external provider calls were involved. Paths and example texts remain in ignored storage.

The [runner](../../backend/scripts/quick_type_prompts.py) selects 64 development cases from the frozen 300 in their saved order. It uses one single-answer case for each of 39 categories, six overlapping routine cases, nine ambiguous cases and ten unmatched cases. Selection maximizes correct first choices, breaking ties by top-three hits, then correct rejections. It writes the winner before loading the 150 evaluation items. The evaluation set has 129 matchable activities and 21 outside the catalog. It was previously used in [Task Type Lab](local/README.md), so it is held out from this prompt search but already familiar. All labels are authored. Normalized full utterances were checked for overlap across the two sets and the support corpus. Related phrases and topics recur.

The reference uses the question “Which category best describes what the person is doing?” with a JSON name field, path strings and “Other activity”. The following comparisons each change one input.

- **Instructions** use “Choose the most specific activity being recorded. Focus on the action, ignoring its destination or purpose.”
- **Criteria** append three fixed illustrative activities to every option including the no-match option. These are support examples 2–4 per label from the local classifier corpus, chosen without using the input query.
- **Few-shot** appends four labeled demonstrations to the instruction, covering gym, taxi, meals and no match. No demonstration was pulled from evaluation data.
- **Structured state** puts the utterance under activity with a constant Quick Tracking source and record-time intent. It supplies no inferred labels or extra personal context.

The fifth approach searches 18 configurations including those four, combinations, alternate instructions, option detail and fallback wording. The development winner attaches examples to the options and omits the question. A separate six-configuration search explores written definitions and alternate question formats. Its winner is evaluated separately. Additional short-question and no-instruction controls are diagnostic only. Each shuffled run permutes all options, including no match, with a fixed per-item seed. Stability means agreement on the exact winning ID, even where two IDs would both earn credit.

## Reproduce

Follow the [native setup](native-choice.md#replay) through the environment exports. Work from the private quick-embeddings directory with the pinned ts bundle, frozen.json, lab/training.json, lab/final.json and lab/criteria.txt. The script checks the hashes of these datasets. Use fresh output directories.

```sh
export TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1
bench="$ROOT/backend/scripts/quick_type_prompts.py"
.native/bin/python "$bench" . prompt-study
.native/bin/python "$bench" . prompt-refine --refine --workers 4
.native/bin/python "$bench" . prompt-controls --controls --workers 3
.native/bin/python "$bench" . prompt-original --remaining prompt-study --workers 6
PYTHONPATH="$ROOT/backend/scripts" .native/bin/python -m unittest discover -s "$ROOT/benchmarks/task-types/local"
```

For the Samsung comparison, use the [assigned Android device prerequisites](samsung/README.md#replay). The phone receives pre-encoded tensors for the baseline and development winner, interleaved for each query. The [test harness](samsung/ChoiceBench.java) measures tensor creation, inference and winning index selection, excluding tokenization, startup and UI. It cleans up the temporary device files. Set SERIAL and AAR for the existing phone harness.

```sh
mkdir prompt-study/phone
(
  cd prompt-study/phone
  ln -s ../../ts/onnx/model_int8.onnx model_int8.onnx
  phone="$ROOT/backend/scripts/quick_type_prompt_phone.py"
  ../../.native/bin/python "$phone" ../.. .. --export
  SERIAL="$SERIAL" AAR="$AAR" bash "$ROOT/benchmarks/task-types/samsung/choice.sh"
  ../../.native/bin/python "$phone" ../.. ..
)
```
