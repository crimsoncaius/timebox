# Explicit Task Type instructions on TS-Ettin-150M

This study tests the [original TypeStrict release](https://huggingface.co/typestrict/TS-Ettin-150M/tree/17da873b49fbfb6af57f135e6bdb4afc7f2444c8) on the same private [300-case snapshot](samsung/README.md) used for embeddings. Each call to the upstream DinahONNX.choice API scores 43 saved paths and one no-match option together. No lexical routing, shortlist, tuning or Timebox classifier is involved. The earlier pairwise classifier's 81/279 and BGE Base's 185/279 are reference scores for the matchable subset only.

## Results

The best prompted run used “Which category best describes what the person is doing?” with the name field and “Other activity” for no match. It got 172 of 279 matchable examples right, but assigned a category to 18 of 21 unmatched examples. The control got three fewer categories right and correctly declined nine more unmatched cases. A six-case difference on a reused sample is weak evidence for preferring one over the other.

| Variant | Correct category /279 | Correct none /21 | False none /279 | Total /300 | Category chosen at ≥99% confidence |
|---|---:|---:|---:|---:|---:|
| control | 169 | 12 | 26 | 181 | 0 |
| existing | 5 | 21 | 272 | 26 | 0 |
| tracking | 43 | 10 | 114 | 53 | 0 |
| short | 127 | 21 | 95 | 148 | 0 |
| shuffled | 44 | 21 | 187 | 65 | 0 |
| direct | 153 | 9 | 34 | 162 | 0 |
| direct_other | 172 | 3 | 3 | 175 | 0 |
| existing_other | 21 | 1 | 9 | 22 | 0 |
| direct_shuffled | 149 | 17 | 41 | 166 | 0 |
| plain_control | 157 | 0 | 2 | 157 | 0 |
| plain_direct | 116 | 4 | 25 | 120 | 0 |
| plain_direct_other | 131 | 0 | 3 | 131 | 0 |
| plain_direct_shuffled | 123 | 12 | 58 | 135 | 0 |
| control_shuffled | 157 | 13 | 21 | 170 | 0 |
| direct_other_shuffled | 162 | 6 | 9 | 168 | 0 |

The last column uses the original uncalibrated confidence output. The existing Quick router's cutoff would accept zero category assignments here. The no-match option strongly affects behavior. With the existing instructions a change in the no-match text reduced none responses from 293 to 10 while accuracy stayed below 9%.

Reordering choices changed 101/300 answers for direct_other, 93 for control, 115 for direct, 145 for plain_direct and 146 for tracking (the row named shuffled). These counts include swaps between acceptable alternatives. A single permutation per query measures sensitivity, not a distribution over permutations.

On the Samsung Galaxy S23 Ultra, both 300-case runs agreed with the Mac on every winning index. Four CPU threads, ONNX Runtime Android 1.23.2, one warmup per run. The timer covers tensor construction through winner selection. Tokenization was done on the Mac. Startup, speech recognition, UI and persistence are excluded.

| Prompt | Correct | Median | p95 |
|---|---:|---:|---:|
| tracking | 53/300 | 179 ms | 231 ms |
| direct_other | 175/300 | 132 ms | 135 ms |

## Method

The [prompts](native-prompts.json) include a verbatim snapshot of the recommendation instructions from the backend. State is a JSON object with the name field unless marked plain, where the input is just the utterance. The default final option is "None of these Task Types suitably classifies the entered name." The other variants replace only that text with "Other activity". Option IDs are opaque. The native wrapper encodes their descriptions, maps predictions back to IDs and returns all 44 probabilities. Shuffled variants permute all 44 options per example, including the no-match option, using Python random seed 20261223.

The first run tested a control, the existing prompt, a detailed tracking prompt, a shorter prompt and shuffled tracking choices. The direct question, alternate no-match wording and plain-text tests are exploratory follow-ups on the same data. The authored answers were already known from the prior study. Treat the numbers as diagnostic. The 21 intended no-match cases mostly concern household chores. The 45 multi-answer examples accept any listed target. A prediction of none on those counts as a miss even though the existing instructions encourage declining ambiguous requests.

## Replay

From the repository root with Python 3.12, create an isolated environment and stage the upstream code and weights. The dataset is private and intentionally untracked. No remote inference is involved. Review upstream code before importing it.

```sh
export ROOT="$PWD"
cd backend/artifacts/task-types/quick-embeddings
uv venv --python 3.12 .native
uv pip install --python .native/bin/python transformers==4.57.3 onnxruntime==1.23.2 numpy==2.5.5
mkdir -p ts/onnx
base=https://huggingface.co/typestrict/TS-Ettin-150M/resolve/17da873b49fbfb6af57f135e6bdb4afc7f2444c8
for f in dinah.py config.json tokenizer.json tokenizer_config.json special_tokens_map.json onnx/model_int8.onnx; do
  curl -fsSL "$base/$f" -o "ts/$f"
done
export HF_HUB_OFFLINE=1 PYTHONPATH="$PWD/ts"
bench="$ROOT/backend/scripts/quick_type_native.py"
.native/bin/python "$bench" frozen.json native --model ts
.native/bin/python "$bench" frozen.json followup --followup --model ts
.native/bin/python "$bench" frozen.json plain --plain --model ts
.native/bin/python "$bench" frozen.json order --order --model ts
```

Use fresh output directories for new runs. Omit `--model ts` to regrade the existing JSONL files. The graph SHA-256 is 8d6d171ef9618b0001803960e1840eecd4222a626be817024e55b983db7bb2c9. The wrapper digest is 727693159eca6da3e1ebc127c9e984a52122922d2c72cb5062ce0749edd9443a.

### Samsung

Use the prerequisites in the [device notes](samsung/README.md#replay) and set SERIAL and AAR. The standalone harness stages pre-encoded question tensors, computes the logits and winning index, and deletes its temporary phone directory on exit. No APK or account changes. From the private snapshot directory, repeat with folder=followup and arm=direct_other for the concise prompt.

```sh
folder=native
arm=tracking
mkdir -p "$folder/phone-$arm"
(
  cd "$folder/phone-$arm"
  ln -s ../../ts/onnx/model_int8.onnx model_int8.onnx
  bench="$ROOT/backend/scripts/quick_type_phone.py"
  ../../.native/bin/python "$bench" ../../frozen.json .. "$arm" --model ../../ts
  SERIAL="$SERIAL" AAR="$AAR" bash "$ROOT/benchmarks/task-types/samsung/choice.sh"
  ../../.native/bin/python "$bench" ../../frozen.json .. "$arm"
)
```
