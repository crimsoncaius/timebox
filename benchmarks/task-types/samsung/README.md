# Quick Tracking on a Galaxy S23 Ultra

December 23, 2026. The private snapshot contains 300 authored phrases using the existing 43-category catalog. No exact case-insensitive phrase overlaps the earlier private pilot. These are proxy labels from one author, not user-verified transcriptions. The distribution emphasizes broad category coverage and does not estimate production traffic.

Before inference, six phrases per category were frozen. Of these, 234 have one target and 24 allow either spelling of two overlapping routine paths. Another 21 scenarios allow multiple categories and 21 have no intended match. No-match examples concentrate on chores. The SHA-256 in the runner pins the snapshot. The file contains a path array and a shuffled array of triples (text, acceptable zero-based path indices, group). The private data and raw logs remain outside version control.

## Ranking on the 279 matchable phrases

| Model | Single /234 | Overlap /24 | Ambiguous /21 | First /279 | Top three /279 |
|---|---:|---:|---:|---:|---:|
| TS-Ettin full | 72 | 3 | 6 | 81 | 156 |
| MiniLM | 137 | 19 | 15 | 171 | 226 |
| BGE Small | 141 | 17 | 13 | 171 | 227 |
| BGE Base | 148 | 19 | 18 | 185 | 230 |
| MiniLM then TS-Ettin | 101 | 15 | 9 | 125 | 226 |
| Small then TS-Ettin | 106 | 16 | 12 | 134 | 227 |
| Base then TS-Ettin | 104 | 14 | 13 | 131 | 230 |

The Mac evaluated all 12,900 query and path pairs once. Hybrids reranked the top three with these same scores. They cannot recover a missed candidate. Rankings force a choice before any rejection rule. Only BGE Base ran on the phone.

## Rejection and errors

Plain nearest-neighbor search assigns all 21 unmatched cases incorrectly. TS-Ettin alone also rejected zero of 21 at its default 0.5 cutoff. With the prior automatic rule (winner at least 0.83, runner-up at most 0.17), full TS-Ettin selected nothing, and Base then TS-Ettin selected 22 with 18 correct.

Exploratory cutoffs selected after seeing results on BGE Base, across all 300 cases:

| Minimum cosine | Minimum lead | Correct / selected | Selected with no target |
|---|---:|---:|---:|
| 0.65 | 0 | 151/221 | 3 |
| 0.70 | 0.05 | 77/82 | 1 |
| 0.75 | 0.05 | 55/58 | 1 |
| 0.80 | 0.10 | 25/25 | 0 |

These are in-sample diagnostics. Even the last row covers only 8.3% of requests and needs a fresh holdout. Similarity is not a probability.

## Phone measurements

Galaxy S23 Ultra SM-S918B, Android 16, CPU, four intra-op threads, ONNX Runtime Android 1.23.2. Three fresh Java processes each verified all 343 token sequences, embedded the catalog, and ranked the same 300 queries. All 900 first choices matched the Mac. Maximum absolute cosine difference was below 0.000001.

| Metric | Result |
|---|---:|
| Warm median / p95 / p99, pooled | 4.27 / 5.02 / 5.31 ms |
| Mac warm median / p95, single thread | 4.23 / 5.77 ms |
| Tokenizer and session initialization through first embedding | 222–224 ms |
| Catalog encoding after warmup | 163–172 ms |
| Process RSS increase at end | 150–153 MiB |

Warm time includes tokenization, one quantized BGE Base inference, CLS normalization, 43 dot products and choosing the winner. Startup excludes process launch and input file loading. The standalone test excludes speech recognition, UI, networking and saving. The 105 MiB model and cold start matter if the process cannot stay resident.

## Replay

Use the [model setup](../embeddings.md#decision-model-comparison-on-december-23) and Python environment with ONNX Runtime 1.23.2. From the private snapshot directory, run the [host scorer](../../../backend/scripts/quick_type_300.py) with absolute model directories. Supply --ettin only when creating the pair cache. The original run used seven independent workers in input order. The runner can regenerate that cache sequentially.

```sh
python "$ROOT/backend/scripts/quick_type_300.py" "$MINI" "$SMALL" "$BASE" --ettin "$ETTIN"
cp "$BASE"/{model_quantized.onnx,tokenizer.json} .
SERIAL="$ASSIGNED_SERIAL" PATH_COUNT=43 AAR="$ORT_ANDROID_AAR" bash "$ROOT/benchmarks/task-types/samsung/run.sh"
python "$ROOT/backend/scripts/quick_type_300.py" "$MINI" "$SMALL" "$BASE"
```

Use a private scratch directory with frozen.json and a dedicated assigned arm64 phone. The [runner](run.sh) needs Android SDK 34, build tools 34.0.0 and JDK 17. It builds a standalone [Java test](BgeBench.java), runs it via app_process, then removes its temporary phone directory. No APK installation or Timebox account access is required.
