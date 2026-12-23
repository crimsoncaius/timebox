# Quick owner model

The trained model scores 13 possible owners on the phone. It cannot issue commands
or supply action arguments. The [API router](../app/services/assistant_ambient.py)
accepts an optional prediction or calls SubQ directly. The hosted
[Dockerfile](../../Dockerfile) excludes the model and ONNX Runtime.

Run `python3 scripts/prepare_phone_router.py` from the repository root with `uv`
on PATH. Add `--ios` for Xcode. Android Gradle and `ios/verify.sh` perform this step.
The script verifies the graph and tokenizer, then stages them under
`artifacts/phone-router/assets/QuickOwner`. Both apps embed those files and run
ONNX Runtime 1.23.2 on CPU. Android uses the Maven AAR. The iOS build extracts
the static XCFramework from the pinned Microsoft.ML.OnnxRuntime NuGet package.
No phone downloads or credentials are needed for inference.

To rebuild just the graph from `backend/`, run the following command.

```sh
uv run --no-project --python 3.12 --with onnx==1.24.0 python scripts/build_quick_owner.py
```

The build needs public access to [TypeStrict's TS-Ettin-150M](https://huggingface.co/typestrict/TS-Ettin-150M/tree/17da873b49fbfb6af57f135e6bdb4afc7f2444c8)
([Apache 2.0](LICENSE)). The [builder](../scripts/build_quick_owner.py) checks
the tokenizer and quantized model digests, extracts the encoder through layer 18,
replaces the original output with Timebox's calibrated three-head classifier
and checks the resulting graph digest. Only the classifier (`head.onnx`) is
stored here in Git. See the [training and export instructions](../../benchmarks/routing/quick/local/targeted/README.md)
to produce a new `bundle/head.onnx`. When replacing it, verify the label order
and update the builder, [mobile verification](../../scripts/prepare_phone_router.py) and
[iOS archive check](../../ios/Testing/verify_archive.py) against the full benchmark export.

Missing or unsupported local inference uses [the SubQ fallback](../../docs/quick-tracking.md#quick-routing).
The [selective fallback evaluation](../../benchmarks/routing/quick/local/selective/README.md)
explains the 99% threshold. Quantized CPU kernels can give slightly different scores near it.
