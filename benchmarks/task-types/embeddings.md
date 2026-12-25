# Quick Tracking with MiniLM

This offline experiment ranks existing Task Type paths. It assumes a single activity has already been identified. It makes no tracking changes. The [fixture](embedding-replay.json) reproduces the 32 synthetic Task Type cases from the December 22 S23 raw seven-stage study. The paths and queries retain their original case. A null answer means no path fits.

From the repository root, using Python 3.12, download weights once and run locally.

```sh
model=$(mktemp -d)
base=https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/main
curl -fsSL "$base/onnx/model_quint8_avx2.onnx" -o "$model/model_quint8_avx2.onnx"
curl -fsSL "$base/tokenizer.json" -o "$model/tokenizer.json"
uv run --no-project --python 3.12 --with numpy==2.5.5 --with onnxruntime==1.32.0 --with tokenizers==0.21.4 python backend/scripts/quick_type_embeddings.py "$model" benchmarks/task-types/embedding-replay.json
```

SHA-256 for the model was `b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21` and for the tokenizer was `be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037`.

For a private replay, supply a local JSON file outside Git with the same schema. Include all current paths except unspecified. Deduplicate Actual Blocks by ID across days. Keep only named blocks with a saved category for historical agreement. An unspecified block has unknown intent. Exclude it or put independently labeled examples in a separate group. Never infer ground truth from model outputs.

The runner mean-pools unpadded token vectors, normalizes them and ranks by cosine similarity against precomputed paths. It uses no matching rules. Top one and top three count only queries with a target. The exploratory acceptance rule requires cosine at least 0.45 and a lead of at least 0.05. These scores are not probabilities. Timings include tokenization, one warm CPU inference and ranking, excluding startup and catalog encoding.

In the synthetic replay all 16 positives ranked first. The rule accepted six positives and two of 16 negatives. Both false assignments selected Swimming, for jogging and washing exercise towels. This makes retrieval worth testing for candidate selection. Automatic assignment needs independent calibration and evaluation on larger catalogs with ambiguous and missing categories.

## Decision model comparison on December 23

Use the [comparison runner](../../backend/scripts/quick_type_compare.py) with the same MiniLM directory as above and the routing-v4 export from the S23 study. The export needs shared-tokenizer.json and shared-int8.{onnx,data,json}. Set ETTIN to that directory. This replay pins ONNX Runtime **1.23.2**. The newer 1.32.0 gave 23/32 full-catalog decisions on the synthetic fixture and 13/20 MiniLM first choices on the private probes. With 1.23.2 all 128 synthetic pair probabilities matched the saved phone scores within 0.00000001. Do not pool results across runtimes.

```sh
for size in small base; do
  mkdir -p "$model/$size"
  url="https://huggingface.co/Xenova/bge-$size-en-v1.5/resolve/main"
  for file in tokenizer.json onnx/model_quantized.onnx; do
    curl -fsSL "$url/$file" -o "$model/$size/${file##*/}"
  done
done
uv run --no-project --python 3.12 --with numpy==2.5.5 --with onnxruntime==1.23.2 --with tokenizers==0.21.4 python backend/scripts/quick_type_compare.py "$model" "$model/small" "$ETTIN" --base "$model/base" benchmarks/task-types/embedding-replay.json
```

Add the private JSON as a second dataset argument to replay the private groups. BGE uses normalized CLS vectors without a query prefix. TS-Ettin evaluates the original query paired with each unmodified path independently. Full scoring uses all 43 paths. Each hybrid reranks the three nearest paths and ignores their embedding scores. No lexical matching or fallback. All timings are warm, single-threaded M4 Pro CPU measurements including retrieval where applicable.

| Method | First choice /20 | Correct after allowing none /20 | Correct automatic selections / attempted | Median / p95 ms |
|---|---:|---:|---:|---:|
| TS-Ettin full | 7 | 7 | 0/0 | 1858 / 1909 |
| MiniLM | 14 | — | — | 0.70 / 1.13 |
| BGE Small | 12 | — | — | 1.28 / 1.89 |
| BGE Base | 17 | — | — | 4.37 / 6.11 |
| MiniLM then TS-Ettin | 15 | 13 | 1/1 | 130 / 131 |
| BGE Small then TS-Ettin | 12 | 11 | 2/3 | 132 / 135 |
| BGE Base then TS-Ettin | 13 | 12 | 1/2 | 138 / 140 |

These 20 authored probes all have an intended match. MiniLM and Base each retrieved 18 targets within three and Small retrieved 20. First choice forces a ranking. The decision model returns none at a best score of 0.5 or below. Automatic selection requires best score at least 0.83 and runner-up at most 0.17. Embeddings have no calibrated acceptance rule here. Full scoring and all three hybrids scored 25/32 on the original synthetic fixture including no-match cases.

On the two saved labels all embedding models ranked both correctly and full scoring ranked neither correctly. On eight analyst-labeled recordings MiniLM, Small, Base and full scoring ranked 6, 8, 6 and 2 correctly respectively. Keep these groups separate. The small sample, approximate labels and lack of private no-match tests limit conclusions about unattended writes. No phone latency was measured in this comparison.
