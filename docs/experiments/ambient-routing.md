# Ambient routing experiments, 15 December 2026

**Decision at the time.** Keep SubQ Snap 1.3 as the default. Test the dense TS-Ettin 150M adapter as a selective first decision on Android. It answered 23 of 45 Timebox probes confidently and got all 23 right. Two confident errors on synthetic test requests, limited context and the small development set rule out a general rollout. These measurements used sequential decisions; see the [current concurrent router](../design/ambient-and-internal-agents.md#router-contract).

[Routing cases and commands](../../benchmarks/routing/README.md) · [Training and evaluation](../../benchmarks/routing/finetune/README.md) · [Android setup](#android-opt-in)

## Full router comparison

At commit `22be22cb`, one trial used the 49 synthetic cases, a fixed date of 2026-12-15, empty references and the production 0.8 confidence gate. Four cases were Quick Tracking, including one deterministic shortcut. The 45 others started with a page decision. Outcomes count correct fallbacks. Exact paths require every expected choice to pass. A wrong early choice can shorten a run. Snap's prompts were developed on these cases.

Times are wall-clock milliseconds per request excluding chat, loading and between-case pacing. Clients were reused, requests sequential per model, some runs concurrent. Snap used SubQ directly. The other hosted models used OpenRouter Decisions. Local runs used an M4 Pro with one ONNX thread, native TinyDecide or llama.cpp on loopback. Small adapters used compact JSON state, the same instructions and labeled options, taking maximum probability as confidence. The two previously adapted Bekko models learned reminder, calendar, search and other labels outside Timebox.

| Model | Outcome /49 | Exact /49 | Full p50 / p95 ms | First page choice correct /45 | First p50 / p95 ms | Rejected / calls | Ungated outcome /49 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Cloud SubQ Snap 1.3 | 49 | 49 | 1000 / 1234 | 45 | 338 / 511 | 0 / 106 | 49 |
| Cloud Microsoft Decision 1.1 | 45 | 42 | 1039 / 1339 | 43 | 363 / 688 | 7 / 104 | 47 |
| Cloud Elephant 9B | 44 | 37 | 1067 / 1962 | 37 | 369 / 1039 | 11 / 99 | 43 |
| Cloud Jev 1.14 | 40 | 36 | 685 / 1022 | 38 | 258 / 520 | 13 / 98 | 42 |
| Cloud Decider Flash 1.3 | 38 | 35 | 962 / 1189 | 42 | 331 / 640 | 14 / 102 | 44 |
| Mac Flash Q6_K | 39 | 36 | 1201 / 1339 | 42 | 413 / 457 | 12 / 103 | 46 |
| Mac Elephant Q4_K_M | 44 | 37 | 2410 / 2624 | 39 | 875 / 877 | 12 / 101 | 44 |
| Mac TS-Ettin 17M | 15 | 1 | 18 / 40 | 9 | 16 / 18 | 48 / 65 | 9 |
| Mac TS-Ettin 32M | 15 | 1 | 39 / 59 | 0 | 39 / 41 | 48 / 48 | 8 |
| Mac TS-Ettin 68M | 15 | 2 | 114 / 168 | 1 | 114 / 117 | 47 / 48 | 15 |
| Mac TS-Ettin 150M | 17 | 3 | 263 / 706 | 9 | 253 / 273 | 46 / 64 | 16 |
| Mac Bekko 17M | 15 | 1 | 40 / 109 | 8 | 39 / 41 | 48 / 63 | 14 |
| Mac Bekko fine-tuned | 12 | 9 | 39 / 108 | 10 | 39 / 41 | 27 / 60 | 17 |
| Mac Bekko distilled | 13 | 7 | 39 / 84 | 6 | 39 / 40 | 37 / 54 | 12 |

TinyDecide returned QUESTION_TOO_LONG on 32 prompts. Its timing and score are invalid. A compact top-choice diagnostic got 21/49. Ungated results replay hosted and GGUF choices with new calls for missing branches, or rerun small models locally. Ignore replay timing. The comparison recorded $0.005086 in OpenRouter usage including diagnostics, excluding direct SubQ charges. No paid calls are required for the local studies.

The archived comparison used provider-specific adapters outside the repo. The routing runner reproduces the scripted protocol and the paid Snap arm only. From `backend/`, run `.venv/bin/python -m scripts.routing_benchmark` offline. Adding `--live` incurs charges.

<details>
<summary>Missed outcome IDs for valid trials</summary>

**Cloud Microsoft Decision 1.1** nav-day, nav-history, work-internal, work-mixed

**Cloud Elephant 9B** nav-day, work-habits, work-internal, work-mixed, quick-internal

**Cloud Jev 1.14** nav-day, nav-trends, nav-history, nav-habit-date, work-habits, work-trends, work-internal, work-mixed, quick-internal

**Cloud Decider Flash 1.3** nav-habits, nav-bring, nav-casual, nav-trends, nav-goals, nav-history, nav-habit-date, work-habits, work-internal, work-mixed, quick-internal

**Mac Flash Q6_K** nav-habits, nav-bring, nav-casual, nav-goals, nav-history, nav-habit-date, work-habits, work-internal, work-mixed, quick-internal

**Mac Elephant Q4_K_M** nav-history, work-habits, work-internal, work-mixed, quick-internal

**Mac TS-Ettin 17M** date-tomorrow, date-yesterday, date-today, nav-habits, nav-bring, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-types, nav-settings, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-compound, work-query, work-day, work-battle, work-calendar, work-trends, work-recurring, work-goals, work-types, work-settings, work-history, work-internal, work-mixed, quick-settings, quick-internal

**Mac TS-Ettin 32M** date-tomorrow, date-yesterday, date-today, nav-habits, nav-bring, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-types, nav-settings, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-compound, work-query, work-day, work-battle, work-calendar, work-trends, work-recurring, work-goals, work-types, work-settings, work-history, work-internal, work-mixed, quick-settings, quick-internal

**Mac TS-Ettin 68M** date-tomorrow, date-yesterday, date-today, nav-habits, nav-bring, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-types, nav-settings, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-compound, work-query, work-day, work-battle, work-calendar, work-trends, work-recurring, work-goals, work-types, work-settings, work-history, work-internal, work-mixed, quick-settings, quick-internal

**Mac TS-Ettin 150M** date-tomorrow, date-yesterday, date-today, nav-habits, nav-bring, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-types, nav-history, nav-date, nav-habit-date, work-habits, work-compound, work-query, work-day, work-battle, work-calendar, work-trends, work-recurring, work-goals, work-types, work-settings, work-history, work-internal, work-mixed, quick-settings, quick-internal

**Mac Bekko 17M** stay-habits, date-tomorrow, date-yesterday, date-today, nav-habits, nav-bring, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-types, nav-settings, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-compound, work-query, work-day, work-battle, work-calendar, work-trends, work-recurring, work-goals, work-types, work-settings, work-internal, work-mixed, quick-settings, quick-internal

**Mac Bekko fine-tuned** stay-calendar, stay-goals, stay-history, date-tomorrow, date-yesterday, date-today, nav-habits, nav-bring, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-types, nav-settings, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-compound, work-query, work-day, work-battle, work-calendar, work-trends, work-recurring, work-goals, work-types, work-settings, work-history, work-internal, work-mixed, quick-settings, quick-internal

**Mac Bekko distilled** stay-calendar, stay-history, date-tomorrow, date-yesterday, date-today, nav-habits, nav-bring, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-types, nav-settings, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-compound, work-query, work-day, work-battle, work-calendar, work-trends, work-recurring, work-goals, work-types, work-settings, work-history, work-internal, work-mixed, quick-settings, quick-internal

</details>

## Fine-tuning Decision 1

These studies score a different task. Each request has a binary stay or route label for its origin. Same-page date navigation counts as stay. The 45 transfer rows contain 44 distinct messages. The 360 test rows pair 180 messages across two origins. Counts on both origins reveal whether the model can change its answer when only the page changes. See the training guide for commands, seeds, generator versions, split sizes, teacher, optimizer and selection procedure.

### Synthetic v1, supervised and distilled scorers

Apple M4 Pro, one ONNX CPU thread, 240 warmups per export. Test comprises 180 paired prompts. Transfer uses existing cases, excluding Quick. Accuracy on accepted test rows uses a validation threshold targeting 99% with 30+ accepted. A dash means no accepted calls. Memory is peak process RSS including Python.

| Model | Training | Test /360 | Both pages /180 | Transfer /45 | Accepted correct/total | Median ms | p95 ms | Peak MiB |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| bekko | base | 174 | 21 | 30 | – | 6.12 | 6.6 | 182 |
| bekko | supervised | 264 | 85 | 28 | 68/71 | 6.14 | 6.55 | 179 |
| bekko | distilled | 267 | 88 | 30 | 61/64 | 6.18 | 6.68 | 168 |
| ts17 | base | 191 | 30 | 21 | – | 3.09 | 3.2 | 139 |
| ts17 | supervised | 221 | 54 | 25 | – | 3.07 | 3.24 | 139 |
| ts17 | distilled | 227 | 62 | 23 | – | 3.07 | 3.23 | 144 |
| ts32 | base | 180 | 0 | 16 | – | 7.56 | 7.97 | 166 |
| ts32 | supervised | 252 | 75 | 31 | 24/27 | 7.51 | 7.82 | 184 |
| ts32 | distilled | 255 | 78 | 30 | – | 7.58 | 8.06 | 165 |
| ts150 | base | 176 | 6 | 18 | – | 48.33 | 49.88 | 527 |
| ts150 | supervised | 279 | 103 | 32 | 91/104 | 48.73 | 50.69 | 437 |
| ts150 | distilled | 281 | 107 | 32 | 60/66 | 49.03 | 51.21 | 466 |

<details>
<summary>Missed Timebox case IDs</summary>


**bekko-base** stay-track, stay-next, stay-calendar, stay-trends, stay-types, stay-history, nav-habits, nav-casual, nav-day, nav-date, nav-habit-date, work-habits, work-day, work-settings, work-mixed

**bekko-supervised** stay-track, stay-next, stay-battle, stay-goals, date-tomorrow, nav-habits, nav-bring, nav-casual, nav-calendar, nav-goals, nav-settings, nav-date, nav-habit-date, work-query, work-settings, work-internal, work-mixed

**bekko-distilled** stay-track, stay-next, stay-battle, date-tomorrow, date-yesterday, nav-habits, nav-casual, nav-calendar, nav-goals, nav-settings, nav-habit-date, work-query, work-settings, work-internal, work-mixed

**ts17-base** stay-plan, stay-calendar, stay-types, stay-history, nav-habits, nav-bring, nav-casual, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-compound, work-day, work-calendar, work-trends, work-recurring, work-goals, work-history, work-internal

**ts17-supervised** stay-track, stay-plan, stay-habits, stay-calendar, stay-recurring, stay-history, nav-habits, nav-casual, nav-calendar, nav-goals, nav-habit-date, work-habits, work-compound, work-query, work-trends, work-goals, work-settings, work-history, work-internal, work-mixed

**ts17-distilled** stay-habits, stay-recurring, stay-history, nav-habits, nav-bring, nav-casual, nav-battle, nav-calendar, nav-trends, nav-goals, nav-types, nav-history, nav-habit-date, work-habits, work-compound, work-query, work-trends, work-goals, work-settings, work-history, work-internal, work-mixed

**ts32-base** nav-habits, nav-bring, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-types, nav-settings, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-compound, work-query, work-day, work-battle, work-calendar, work-trends, work-recurring, work-goals, work-types, work-settings, work-history, work-internal, work-mixed

**ts32-supervised** stay-next, stay-settings, date-tomorrow, nav-habits, nav-day, nav-calendar, nav-recurring, nav-goals, nav-types, nav-assistant, nav-date, nav-habit-date, work-goals, work-types

**ts32-distilled** stay-next, date-tomorrow, nav-habits, nav-casual, nav-day, nav-calendar, nav-recurring, nav-goals, nav-types, nav-assistant, nav-date, nav-habit-date, work-habits, work-goals, work-types

**ts150-base** nav-bring, nav-casual, nav-day, nav-battle, nav-calendar, nav-recurring, nav-goals, nav-types, nav-settings, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-compound, work-query, work-day, work-battle, work-calendar, work-trends, work-recurring, work-goals, work-types, work-settings, work-history, work-internal, work-mixed

**ts150-supervised** stay-next, stay-types, nav-casual, nav-day, nav-recurring, nav-types, nav-history, nav-date, nav-habit-date, work-habits, work-compound, work-trends, work-internal

**ts150-distilled** stay-next, stay-types, nav-casual, nav-day, nav-recurring, nav-types, nav-history, nav-habit-date, work-habits, work-compound, work-trends, work-goals, work-internal


</details>

### Synthetic v2, frozen head control and LoRA

The training set grew to 6,646 examples. The new head averages token embeddings and produces one logit per origin. Frozen trains the head alone. Paired LoRA also adapts the last three blocks. Dense LoRA adds inferred route labels for other pages. Compare within this study because the input representation and training set both changed since v1.

Synthetic v2, seed 17, M4 Pro. One ONNX CPU thread, 240 warm-up calls then 360 timed calls including tokenization. The new classifier scores each current page independently. The previous reference used the original prompts and distillation. Dense is an exploratory LoRA variant added after inspecting Bekko errors. See the suite guide for training details.

| Model | Method | Epoch | Test /360 | Both origins /180 | Timebox /45 | Test accepted correct / accepted | Timebox accepted correct / accepted | Median / p95 ms | File / peak RSS MiB |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Bekko 17M | frozen | 4 | 269 | 104 | 29 | none | none | 2.21 / 2.31 | 27.8 / 185 |
| Bekko 17M | lora | 2 | 267 | 100 | 28 | none | none | 2.23 / 2.35 | 28.0 / 171 |
| Bekko 17M | dense | 2 | 269 | 105 | 28 | 58/61 | 5/5 | 2.15 / 2.22 | 28.0 / 170 |
| TS-Ettin 150M | frozen | 8 | 329 | 155 | 42 | 291/307 | 35/36 | 49.27 / 50.36 | 186.8 / 660 |
| TS-Ettin 150M | lora | 2 | 329 | 152 | 43 | 217/219 | 22/22 | 49.11 / 50.33 | 187.2 / 693 |
| TS-Ettin 150M | dense | 2 | 333 | 154 | 43 | 244/246 | 23/23 | 48.99 / 50.54 | 187.2 / 768 |

Acceptance threshold chosen for 99% validation accuracy with at least 30 accepted. Peak process memory includes Python. Short requests only, 22 content tokens maximum.

<details>
<summary>Missed Timebox case IDs</summary>


**bekko-frozen** stay-battle, stay-calendar, nav-habits, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-settings, nav-history, nav-assistant, nav-date, nav-habit-date, work-habits, work-query, work-goals

**bekko-lora** stay-battle, stay-calendar, nav-habits, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-goals, nav-settings, nav-history, nav-date, nav-habit-date, work-habits, work-query, work-goals, work-internal

**bekko-dense** stay-battle, stay-calendar, nav-habits, nav-casual, nav-day, nav-battle, nav-calendar, nav-trends, nav-recurring, nav-goals, nav-settings, nav-history, nav-date, nav-habit-date, work-habits, work-query, work-goals

**ts150-frozen** stay-battle, stay-calendar (accepted), nav-assistant

**ts150-lora** date-yesterday, nav-habits

**ts150-dense** nav-habits, nav-assistant

</details>

### What failed and why the gate matters

Distillation improved TS150 test accuracy slightly over supervision but left transfer at 32/45. The v2 frozen TS150 head already scored 329/360 and got both origins right more often than dense LoRA. Its gate also accepted 16 test errors and one transfer error. Paired LoRA made fewer confident errors but covered fewer requests. Dense LoRA misclassified two accepted test rows. It routed “I forgot to log Research this morning” away from Day and kept “I just started Gardening, clock me in” in Habits. Both transfer mistakes were false stays that fell below the cutoff.

The dense run used one seed and was added after examining errors. The same validation split selected the epoch, temperature and cutoff. There were 168 accepted validation rows. A 99% validation target gives no guarantee on unseen traffic. Shared templates, inferred negatives, artificial page balance and short English requests limit generalization. A fresh held-out sample with ambiguous requests, corrections and real page frequencies is needed before expanding access.

A local rerun regenerated identical v2 splits and reproduced the counts, temperature and cutoff. Warm median was 50.49 ms and p95 was 53.81 ms. The study reports above reflect the original runs.

### Quantization diagnostic

The pinned graph already uses 76 MatMulInteger operators. The last three transformer blocks include FP32 weights. On the same Mac, apply ONNX Runtime 1.23.2 dynamic signed int8 quantization to MatMul, first directly and then separately after basic graph optimization. Use the v2 evaluator inputs and one thread, warm with 240 validation rows and **hold the original temperature and cutoff fixed**. Compare against the original predictions.

| Export | MiB | Test correct /360 | Correct / accepted | Changed gate /360 | Transfer correct /45 | Transfer correct / accepted | Test median / p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 187.24 | 333 | 244/246 | 0 | 43 | 23/23 | 48.99 / 50.54 |
| Direct | 186.37 | 334 | 246/248 | 2 | 43 | 23/23 | 52.50 / 54.99 |
| Basic optimization first | 143.08 | 316 | 208/212 | 62 | 42 | 20/20 | 46.19 / 48.50 |

The direct pass barely reduced size. The smaller graph changed five transfer acceptance decisions. Treat both as diagnostics. Any replacement needs its own calibration and fresh validation. To create the two candidates in a disposable copy of the v2 output directory, run the following Python.

```python
import onnxruntime as ort
from onnxruntime.quantization import QuantType, quantize_dynamic

source = "ts150-dense.onnx"
options = ort.SessionOptions()
options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
options.optimized_model_filepath = "basic.onnx"
ort.InferenceSession(source, options)
for path in [source, "basic.onnx"]:
    quantize_dynamic(path, path + ".int8.onnx", op_types_to_quantize=["MatMul"],
                     weight_type=QuantType.QInt8)
```

## Android opt-in

The experiment is off by default. Use a single-user debug build on a disposable emulator. Dev accounts intentionally disable providers. Only the debug opt-in loads these experimental Ambient weights. The separate [Quick owner](../quick-tracking.md#quick-routing) bundles its own model and uses ONNX Runtime in all mobile variants. Use only authorized local files and keep them private. Redistribution rights have not been established.

1. Start the ordinary backend with `AMBIENT_LOCAL_ROUTER=true` and the usual SubQ configuration. SubQ and chat calls can cost money. A missing SubQ key preserves existing behavior. Disable the flag and restart to ignore all client scores.
2. From `android/`, build with the commands below. Set the review API URL to your isolated server. Follow the [device workflow](../agents/t3-devices.md) to install the debug APK as `com.timebox.android.ambientrouter`. Set `ANDROID_SERIAL` to the assigned emulator, `OUT` to the private LoRA run and `WEIGHTS` to the tokenizer bundle.
3. Copy the files to app-private storage using the commands below and relaunch through the device workflow. The session loads once per process. Restart after replacing files. Rebuild without the Gradle flag to stop device inference.

```sh
./gradlew -PambientLocalRouter=true -PreviewApplicationIdSuffix=.ambientrouter \
  -PreviewApiBaseUrl=http://10.0.2.2:18062/ :app:assembleDebug :app:assembleDebugAndroidTest

pkg=com.timebox.android.ambientrouter
adb shell run-as "$pkg" mkdir -p no_backup
for file in "$OUT/ts150-dense.onnx" "$WEIGHTS/ts150-tokenizer.json"; do
  adb shell -T "run-as $pkg sh -c 'cat > no_backup/$(basename "$file")'" < "$file"
done
```

[LocalRouter.kt](../../android/app/src/localRouter/java/LocalRouter.kt) verifies SHA-256 hashes for the measured files. Re-training can change the bytes. Do not substitute a different export without validating the tokenizer, output order, confidence calibration and hashes together.

Android uses the pinned byte-level BPE merges for printable ASCII. Unsupported characters, added tokens including repeated spaces, messages over 256 characters or 22 content tokens, unavailable files and runtime failures omit the score. Input IDs are CLS 50281, content, SEP 50282 and PAD 50283 up to length 64. The boolean mask is true for non-padding tokens. Columns follow `data.groups` in order.

```text
day habits battle_plan chronicle trends goals recurring task_types settings change_history
```

The app sends only the current page's raw logit in `ts150_dense_v1` alongside the ordinary request. [The server](../../backend/app/services/assistant_ambient.py) accepts a binary choice when `sigmoid(abs(logit) / 1.1050137103527577) >= 0.953414046019884`. Positive means route. Prior screen references, pending corrections, selections, date ranges and Day stays use the existing path. Day's first decision can also select yesterday, today or tomorrow. Quick Tracking and direct handoffs retain their own paths. On the 45 empty-context probes, the Day safeguard alone reduces potential skips from 23 to 20. Context can reduce coverage further. The trace attribute `assistant.local_decision_used` records whether this step was skipped.

A client can forge its score. It cannot supply a destination, authorize tools or bypass approval through this field. Existing server-side specialist scopes, proposals and confirmations still apply. The message still reaches the server. Even requests that fall back pay local inference cost, including any cold start.

### Offline checks

From `backend/`, run `.venv/bin/python -m pytest -q tests/test_ambient_runtime.py tests/test_routing_benchmark.py`. For Android, optionally copy the private synthetic evaluator predictions to enable the full replay, then run the instrumentation class from `android/` against the installed opt-in build.

```sh
adb shell -T "run-as $pkg sh -c 'cat > no_backup/ts150-dense-predictions.json'" \
  < "$OUT/ts150-dense-predictions.json"
adb install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell am instrument -w -e class com.timebox.android.ui.assistant.LocalRouterTest \
  "$pkg.test/androidx.test.runner.AndroidJUnitRunner"
adb logcat -d -s LocalRouterTest:I
```

On a Pixel 9 API 37 emulator with ONNX Runtime Android 1.23.2, all 45 transfer and 354 printable-ASCII test rows matched desktop probabilities within 0.0001 and had identical gate decisions. Six non-ASCII test rows were outside the supported subset. After the transfer replay, test median was 52.51 ms and p95 was 55.07 ms, including dispatch and tokenization. A separate transport smoke test used the actual Android model and an isolated API with scripted provider replies. “Show me Time Goals” called destination then action. “Open Task Types” called stay, destination and action. Both navigation streams completed and were acknowledged. This checks call order only. Physical phone latency, energy, memory pressure, cold starts and end-to-end savings with live providers remain unmeasured.
