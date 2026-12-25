# Task Type Lab

This standalone Android experiment classifies one short English activity against a snapshot of a private Task Type catalog. The user can enter their own text and see three suggestions. It has no network permission, no Timebox credentials and no write path to a planner. It does not detect requests to stop or switch a timer, interpret timestamps, or transcribe voice. The production apps are unchanged.

## Results

The final model was frozen before authoring the last 150 entries. On the Galaxy S23 Ultra (SM-S918B) the [Android implementation](ActivityClassifier.java) reproduced the host tokenizer IDs, first three choices in order and review decisions on all 710 inputs. Scoring the final 150 against the separately saved labels gave 136 correct first choices (90.7%). The right answer was in the first three on all 150. Of 102 strong suggestions, 99 were correct (97.1% precision at 68% coverage). Treat this as a suggestion tool. It is not validated for unattended tracking writes.

| Set | Path embedding only | Fitted first choice | Correct no-match | Correct / strong |
|---|---:|---:|---:|---:|
| Original 300, development | 185/300 | 293/300 | 21/21 | 243/243 |
| First 200, used in subsequent analysis | 104/200 | 194/200 | 28/28 | 149/149 |
| Difficult 60, development | 26/60 | 57/60 | 9/10 | 40/42 |
| Last 150, held back | 76/150 | 136/150 | 20/21 | 99/102 |

The path baseline always gives a category. On the 129 final entries with a valid path it got 76 right, compared with 116 for the fitted model. Two examples with an incidental vehicle reference ended up classified as transportation although eating and sleeping were the primary activities. Another strong error confused client work with a personal project.

All inputs are authored for the 43 saved paths. They include equivalent routine paths and a designated unspecified outcome, with a limited range of out-of-catalog activities. The splits were checked for normalized phrase duplication. Synonyms and activity families recur. Labels reflect a single author's expectations, not confirmed user preferences. The last 150 are three phrases per saved path plus 21 unmatched phrases. The Android run used text, not microphone audio. A more representative assessment would need confirmed outcomes on real entries.

Warm time including tokenization, embedding, scoring all classes and ranking on the phone was 5.09 ms median, 6.23 ms p95 and 7.73 ms p99 across 710 entries. Initialization through the first inference took 256 ms. The interactive lab waits 170 ms after typing to avoid reclassifying every keystroke. These measurements exclude that delay.

## Model

The [trainer](../../../backend/scripts/quick_type_fit.py) uses the pinned quantized BGE Base encoder with 768-dimensional normalized CLS vectors. Each saved path and its labeled descriptions provide support vectors. The final class has examples of activities outside the catalog. Training uses 944 short illustrative phrases, including command variants, and 43 category paths. These examples are private, as are the fitted weights and evaluation inputs. No lexical matching or remote classifier is used.

Subtract half the support mean and normalize each vector. Fit all classes jointly by ridge regression with regularization 0.3. Add 0.2 times the normalized class centroid to each weight vector. At inference add 0.25 times the cosine to the nearest support in each class. A suggested path is strong when it leads by at least 0.10 and the nearest support cosine is at least 0.54. Neither number is a probability. Unspecified never counts as strong. The same classifier drives the phone test and the lab screen.

The initial fit used 670 vectors. On the 60 difficult entries it got 50 first choices and 32 of 36 strong decisions correct. We added examples contrasting activities and incidental context, plus variations in command phrasing. The final 987-vector profile is 3,171,246 bytes alongside the 110,083,337-byte encoder. The catalog is fixed at build time. Refit and replace the profile after adding, merging or renaming paths. The profile includes user-specific labels and representations. Do not publish it or commit private data.

## Reproduce locally

Use the [BGE Base download instructions](../embeddings.md#decision-model-comparison-on-december-23) with ONNX Runtime 1.23.2, tokenizers 0.22.2, NumPy 2.5.5 and Python 3.12. The private lab directory contains model_quantized.onnx, tokenizer.json and training.json. The training file maps each path to an array of string examples, with unspecified last. Each evaluation JSON file is an array containing the ordered path list without unspecified and a list of [utterance, acceptable zero-based indices] rows. An empty index list means unspecified. The training and test files are intentionally ignored by Git. The first 300 cases use the earlier snapshot with an additional group column.

From the repository root:

```sh
export ROOT="$PWD"
export PYTHONPATH="$ROOT/backend/scripts"
export LAB="$ROOT/backend/artifacts/task-types/quick-embeddings/lab"
export SRC="$ROOT/benchmarks/task-types/local"
cd "$LAB"
../.native/bin/python "$SRC/test_fit.py"
../.native/bin/python "$ROOT/backend/scripts/quick_type_fit.py" . ../frozen.json holdout.json stress.json final.json
```

The trainer writes classifier.bin and queries.json. SHA-256 of the final profile is 4ea9644fac24e4884ef54bae6a52d647c3636c3cf71bdf80feab1e53ed6bb356. The final test set digest is be85d87b4e7738443b7bf88f475afb102db6c88457465552edaca0c709cde7b0.

Use an explicitly assigned arm64 Android device with API 31 or later, JDK 17, SDK 34 and build tools 34.0.0. Set SERIAL and AAR to the device serial and the absolute path of onnxruntime-android-1.23.2.aar. Run the [test harness](Verify.java) and build the separate lab APK with the following commands:

```sh
SERIAL="$SERIAL" AAR="$AAR" bash "$SRC/build.sh" verify
AAR="$AAR" bash "$SRC/build.sh" apk
```

The harness checks every token sequence, top three and review flag and removes its temporary phone files. The APK is a debug-only shell. Install TaskTypeLab.apk as org.timeboxlab.classifier using the assigned Device panel. Before first launch, copy only the model assets into its private files directory:

```sh
adb -s "$SERIAL" shell run-as org.timeboxlab.classifier mkdir -p files
for f in classifier.bin tokenizer.json model_quantized.onnx; do
  adb -s "$SERIAL" shell -T "run-as org.timeboxlab.classifier sh -c 'cat >files/$f'" < "$f"
  adb -s "$SERIAL" shell run-as org.timeboxlab.classifier sha256sum "files/$f"
done
```

Launch Task Type Lab in the Device panel. Try a strong suggestion, an uncertain phrase and an unrelated activity. Check that clearing the entry hides suggestions. The APK is for private local testing only.
