# Local Quick owner model · 23 December 2026

See the [targeted training and calibration results](targeted/README.md) for the follow-up experiment.

## Frozen comparison

Choose the highest raw development score across two heads and three seeds. Token pooling, seed 29, scored 271/300. Freeze it before testing. Its checkpoint SHA-256 is fde9c267ec974d5e936a2795b1305ec7f0bfd85d67f499be1bd8ba94713a4798. Compare single-model top choices on [120 new synthetic messages](fresh.psv) against the same timer-aware SubQ Snap 1.3 contract as before, with no running activity. Use a three percentage point difference as an exploratory practical tolerance. Report paired uncertainty. Also compare both using the same tracking-only 0.80 policy. No threshold tuning. Use the earlier 200 as a retrospective check only. No execution, scheduling or tracking interpreter changes.

## Findings

This first experiment led to [selective cloud fallback](selective/README.md). Choosing the owner is separate from deciding whether there is enough information to record an activity. These tests never execute a request.

| Fresh 120 | Correct | Wrong destination | Unnecessary question | Wrongly sent to tracking |
| --- | ---: | ---: | ---: | ---: |
| Local winner | 106 (88.3%) | 14 | 0 | 3 |
| Snap winner | 109 (90.8%) | 5 | 6 | 3 |
| Local with tracking gate | 105 (87.5%) | 13 | 2 | 2 |
| Snap with tracking gate | 110 (91.7%) | 2 | 8 | 0 |

The last column is a subset of wrong destinations. A correct clarification counts as correct. The gate changes a tracking prediction below 0.80 confidence to clarification. Local confidence is the largest softmax probability. Snap supplies a separate confidence field. The same numeric cutoff need not give equal coverage or risk. [Local predictions](local.jsonl) and [Snap predictions](snap.jsonl) retain all 13 probabilities.

Local alone got eight messages right and Snap alone got eleven right before the gate. The raw difference of −2.5 percentage points falls inside the exploratory tolerance, but the paired 95% bootstrap interval is −9.2 to +5.0 points. The gated difference is −4.2 points (−11.7 to +3.3). Neither establishes parity. The intervals resample paired messages 10,000 times, treating them as independent. Related phrasings could make these intervals optimistic.

The fresh examples are synthetic English, written and labeled in the same study using the [owner contract](../../quick-owner.md). They include 20 tracking and 20 Habit examples and cover all 13 owners. They have no independent human adjudication or production frequency weighting. We checked normalized text overlap against training. Similar intent and wording across sets are possible. There is no running timer, saved Habit or Task evidence in this comparison.

Four of the 14 raw local misses were Habit requests. Two went to recurring work, one to Chronicle and one to Change History. Another four needed clarification. “In about an hour maybe” scored above 99% for tracking and “Make the change we discussed” above 98% for Change History. A higher tracking threshold alone would miss important errors.

**Next experiment.** Train on contrasting examples of fragments versus executable requests, Habit checkmarks versus definitions, and tracking versus adjacent owners. Compare against this frozen local model. Fit any calibration or abstention rule on separate development data, then compare wrong destinations at a matched question rate on a new independently reviewed set. Keep these 120 for regression checks.

## Earlier 200 and disputed labels

These messages had already been examined. The following sensitivity analysis preserves the [original labels](../holdout.jsonl). The new 120 are unaffected.

| Scoring rule | Local winner | Snap winner | Local gated | Snap gated |
| --- | ---: | ---: | ---: | ---: |
| Original | 174/200 | 187/200 | 173/200 | 192/200 |
| Omit three disputed messages | 172/197 | 184/197 | 171/197 | 192/197 |
| Also accept clarification on those three | 174/200 | 187/200 | 173/200 | 195/200 |

After gating, Snap asked for clarification on all three. Local chose tracking on “Leaving for the office now” and “Did 600 seconds of breathing”, and Habits on “Log 90s of planks”. Omitting them leaves 23 wrong destinations for local and zero for Snap after gating. The routing score cannot establish whether any downstream handler would resolve the missing time correctly.

## Training and export

The 9,456 distinct training messages comprise 5,476 direct owner examples, 2,556 transferred examples where the stay and destination labels agreed, and 1,424 generated additions. [Preparation](features.py) reuses the earlier label corrections, remaps single tracking commands from Day in the transferred data and excludes evaluation messages. The training JSON SHA-256 is `b396c82a02a29c94446c882b3248a6625bcfb936de90affab9945519deef53e5`.

Both heads used the frozen TS-Ettin encoder and trained for 18 epochs. The previous local baseline scored 213/300. With expanded training, the mean head scored 263, 266 and 257, and projecting each token before max and mean pooling scored 267, 271 and 266 for seeds 17, 29 and 53 respectively. These [development scores](development.json) were used for model selection. Several changes separate the previous baseline from this run.

The [standalone ONNX check](export.json) matched all 332 choices and confidence cutoff decisions, including 12 additional idle inputs used only for export verification. Maximum confidence difference was 0.00000346. On this Mac with four CPU threads, loading took 201 ms, first inference 18.8 ms, then median 15.2 ms and p95 16.2 ms including tokenization. This message-only prototype accepts up to 22 content tokens. Phone and end-to-end performance remain untested. The model bundle is a local build artifact.

## Reproduce

From `backend/`, run `uv run --extra dev --extra eval python -m scripts.quick_local` to replay archived results offline. No model files or API keys are required for replay. Explicit `--live` collects missing Snap predictions in `artifacts/q1-local/snap.jsonl` with up to 120 paid calls.

To rebuild from the repository root, set `D` to the existing routing-v4 artifact directory containing `train.json`, `shared.npz`, `ts150-prefix.onnx` and `shared-tokenizer.json`. Those large inputs are outside Git. The commands below reuse the archived cloud answers and write to the local artifact directory.

```sh
Q=benchmarks/routing/quick/local
A=artifacts/q1-local
run_local_owner() {
  uv run --no-project --python 3.12 --with torch==2.15.0 --with tokenizers==0.23.3 \
    --with numpy==2.0.2 --with onnxruntime==1.23.2 --with onnx==1.24.0 python "$@"
}
run_local_owner "$Q/features.py" "$D" "$A"
run_local_owner "$Q/fit.py" "$A"
(cd backend && uv run --extra dev --extra eval python -m scripts.quick_local --export)
run_local_owner "$Q/predict.py" "$D" "$A"
run_local_owner "$Q/export.py" "$D" "$A"
cp -n "$Q/snap.jsonl" "$A/snap.jsonl"
(cd backend && uv run --extra dev --extra eval python -m scripts.quick_local --answers "../$A")
```
