# Quick owner model

The [API router](../app/services/assistant_ambient.py) uses this model for Q1.
The model scores 13 possible owners. It cannot issue commands or supply action arguments.
The hosted [Dockerfile](../../Dockerfile) builds and checks the model automatically.
No model download happens when serving a request.

To enable the same local inference in a source checkout, run from `backend/` and restart the API.

```sh
uv run --no-project --python 3.12 --with onnx==1.24.0 python scripts/build_quick_owner.py
uv run --extra dev --extra eval python -m pytest tests/test_quick_owner.py
```

The build needs public access to [TypeStrict's TS-Ettin-150M](https://huggingface.co/typestrict/TS-Ettin-150M/tree/17da873b49fbfb6af57f135e6bdb4afc7f2444c8)
([Apache 2.0](LICENSE)). The [builder](../scripts/build_quick_owner.py) checks
the tokenizer and quantized model digests, extracts the encoder through layer 18,
replaces the original output with Timebox's calibrated three-head classifier
and checks the resulting graph digest. Only the classifier (`head.onnx`) is
stored here in Git. See the [training and export instructions](../../benchmarks/routing/quick/local/targeted/README.md)
to produce a new `bundle/head.onnx`. When replacing it, verify the label order
and update the expected graph digest in the builder and [runtime](../app/ai/quick_owner.py)
against the full benchmark export.

Missing or unsupported local inference uses [the SubQ fallback](../../docs/quick-tracking.md#quick-routing).
The [selective fallback evaluation](../../benchmarks/routing/quick/local/selective/README.md)
explains the 99% threshold. Quantized CPU kernels can give slightly different scores near it.
