# Local stay or route study

Measure Ambient decision 1 only. The synthetic v1 generator in data.py assigns a request to one of ten pages. Each message appears once on that page and once elsewhere. The label is 0 for stay and 1 for route. Split and zero-based row index identify each case with Python 3.12 and seed 921. Train, validation and test use different templates and topics (960, 240 and 360 rows). The transfer set uses the 45 non-Quick cases in ../cases.json in file order. Date changes on the current page count as stay. A single canonical page is an assumption, especially for ambiguous requests. Templates repeat within each split. These are synthetic probes, not independent production samples.

## Reproduce locally

Use a fresh output directory and the original local model bundle. No paid providers or API keys. The run used Python 3.12 with torch 2.15.0, numpy 2.5.5, onnx 1.23.2, onnxruntime 1.23.2, tokenizers 0.23.3 and requests 2.34.2. WEIGHTS contains bekko-model.onnx, {ts17,ts32,ts150}-model_int8.onnx, matching NAME-tokenizer.json and TS NAME-config.json files. Tensor names are specific to those exports. Use the Decider Flash v1.3 Q6_K server with support for /v1/systemone in another terminal.

```sh
llama-server -m flash.gguf -np 1 -c 512 -b 512 -ub 512 --no-webui --cache-ram 0 --host 127.0.0.1 --port 19662
```

From the repository root with the Python environment active and WEIGHTS set to an absolute directory, run

```sh
suite="$PWD/benchmarks/routing/finetune"
out="$PWD/artifacts/routing/finetune-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out" && cd "$out"
python "$suite/data.py" "$suite/../cases.json"
python "$suite/teacher.py"
for name in bekko ts17 ts32 ts150; do
  python "$suite/model.py" "$name"
done
python "$suite/train.py" bekko ts17 ts32 ts150
python "$suite/evaluate.py"
```

The teacher sees training requests only. Keep the prompt and candidate order fixed. Bekko updates its final feed-forward block, norms and choice weight. TS-Ettin updates the scorer in float32 above the frozen int8 encoder. These differ in trainable capacity. Each arm runs 12 epochs with seeds 17, 29 and 43, AdamW at 0.0005 and batch size 32. Supervised uses label cross-entropy. Distilled combines 65% label loss with 35% temperature-scaled KL at T=2. Select the lowest validation cross-entropy per arm, fit temperature on validation and take the widest validation coverage with at least 30 accepted and 99% correct. No eligible threshold means abstain on all. The same validation data serves multiple purposes, so check the frozen cutoff on both unseen sets.

Results in results.json include warm single-thread ONNX CPU timing for 360 test calls after 240 validation calls, including tokenization and decision, excluding model load. Peak RSS includes Python and runtime allocations in a fresh process per export. The evaluator checks validation probabilities against cached predictions. The both field counts messages correct on both pages out of 180. Each *-predictions.json row records page, message, label, prediction, calibrated route probability and acceptance. Per-arm JSON logs record checkpoint selection. Keep the ONNX exports and teacher cache local.

## Second experiment with LoRA

Use the same environment and local WEIGHTS directory, on a Mac with PyTorch MPS. This run needs no teacher, network or API keys. Start from the repository root in a fresh directory.

```sh
suite="$PWD/benchmarks/routing/finetune"
out="$PWD/artifacts/routing/lora-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out" && cd "$out"
python "$suite/expand.py" "$suite/../cases.json"
for name in bekko ts150; do
  python "$suite/encoder.py" "$name"
  python "$suite/adapt.py" "$name"
  python "$suite/export_lora.py" "$name"
  for method in frozen lora dense; do
    python "$suite/evaluate.py" "$name" "$method" > "$name-$method-results.json"
  done
done
```

Synthetic v2 uses 3,323 messages paired with two origins each. The generator extends v1 with new activity topics, direct navigation, paraphrases and 48 two-domain requests labeled route from either origin. Some generated phrasing is awkward. Cases use v2 split and zero-based row number with seed 73 for expansion. Validation, test and transfer are unchanged. Template variants share vocabulary and intent. Transfer has 16 stay and 29 route cases.

The input is a short request (maximum 22 tokens plus two special tokens). The classifier averages contextual token embeddings and returns ten binary route logits ordered by data.groups. Select only the current page's logit. This experiment cannot choose a destination or handle a new page without training. Original prompt and option scoring are removed, so compare LoRA to the frozen control to isolate its effect. The ONNX prefix uses 24 positions for Bekko and 64 for TS-Ettin. The final three blocks use 24 positions with FP32 weights, including dequantized TS weights.

Each arm starts from the same head initialization, trains for ten epochs with seed 17 and batch size 128, and selects by validation cross-entropy. AdamW learning rates are 0.002 for the head and 0.0006 for rank-8 LoRA updates on the last three blocks' attention and feed-forward projections. Frozen trains only the new classifier. LoRA trains both on the paired origins. The exploratory dense arm also infers route labels for every other origin, weighting route by 1/9 and stay by 1. It was added after checking Bekko errors. Training logs use [epoch, validation loss, validation accuracy]. Each results file and predictions file follows the v1 evaluator format. Measure only these short inputs on the local CPU. Do not extrapolate to mobile devices or unrestricted chat.
