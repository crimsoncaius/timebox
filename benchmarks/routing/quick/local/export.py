"""Bundle the selected Q1 head with its frozen encoder and replay on host CPU."""

import hashlib
import io
import json
import shutil
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
import onnx
import onnxruntime as ort
import torch
from fit import OwnerHead
from tokenizers import Tokenizer


class MaskedHead(torch.nn.Module):
    def __init__(self, net):
        super().__init__()
        self.net = net

    def forward(self, states, mask):
        return self.net(states[:, :24], mask[:, :24]).softmax(1)


def export(root, out):
    ckpt = torch.load(out / "token-29.pt", map_location="cpu", weights_only=True)
    net = OwnerHead(ckpt["method"])
    net.load_state_dict(ckpt["weights"])
    records = {r["id"]: r for r in map(json.loads, (out / "local.jsonl").read_text().splitlines())}
    bundle_and_verify(root, out, net, ckpt["labels"], records, 0.8, "Scores are uncalibrated.")


def bundle_and_verify(root, out, net, labels, records, cutoff, score_note):
    if ort.__version__ != "1.23.2":
        raise ValueError("Use ONNX Runtime 1.23.2")
    torch.set_num_threads(4)
    model_path = root / "ts150-prefix.onnx"
    if (
        hashlib.sha256(model_path.read_bytes()).hexdigest()
        != "28aa039353f600fc5b2839ff9699877c04f13c192278ab380d90b2310bd67491"
    ):
        raise ValueError("Wrong prefix")
    buffer = io.BytesIO()
    model = onnx.load(model_path)
    torch.onnx.export(
        MaskedHead(net).eval(),
        (torch.zeros(1, 64, 768), torch.ones(1, 64, dtype=torch.bool)),
        buffer,
        dynamo=False,
        opset_version=18,
        input_names=[model.graph.output[0].name, "pad_mask"],
        output_names=["owner_probabilities"],
    )
    head = onnx.load_from_string(buffer.getvalue())
    model.graph.node.extend(head.graph.node)
    model.graph.initializer.extend(head.graph.initializer)
    del model.graph.output[:]
    model.graph.output.extend(head.graph.output)
    onnx.checker.check_model(model)
    bundle = out / "bundle"
    bundle.mkdir(exist_ok=True)
    onnx.save(head, bundle / "head.onnx")
    onnx.save(model, bundle / "owner.onnx")
    shutil.copyfile(root / "shared-tokenizer.json", bundle / "tokenizer.json")
    (bundle / "labels.json").write_text(json.dumps(labels))
    (bundle / "README.md").write_text(f"""# Quick owner research export

Message-only CPU classifier. Use ONNX Runtime 1.23.2, four intra-op threads and one inter-op thread. Load tokenizer.json with Hugging Face tokenizers, disable padding and truncation and encode with add_special_tokens=False. Reject inputs longer than 22 tokens. Wrap with 50281 and 50282, then right pad to 64 with 50283. Pass ids (int64, 1 by 64) and pad_mask (boolean, ids != 50283). Output owner_probabilities uses labels.json order. {score_note} This export does not apply fallback or authorize any action.
""")
    start = perf_counter()
    tok = Tokenizer.from_file(str(bundle / "tokenizer.json"))
    tok.no_padding()
    tok.no_truncation()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    session = ort.InferenceSession(str(bundle / "owner.onnx"), opts, providers=["CPUExecutionProvider"])
    load_ms = (perf_counter() - start) * 1000
    times = []
    diffs = []
    messages = json.loads((out / "messages.json").read_text())
    if records.keys() != messages.keys():
        raise ValueError("Mismatched prediction archive")
    for uid, msg in messages.items():
        start = perf_counter()
        ids = [50281, *tok.encode(msg, add_special_tokens=False).ids, 50282]
        if len(ids) > 24:
            raise ValueError("Message exceeds 22 tokens")
        x = np.array([ids + [50283] * (64 - len(ids))], dtype=np.int64)
        y = session.run(None, {"ids": x, "pad_mask": x != 50283})[0][0]
        choice = labels[int(y.argmax())]
        confidence = float(y.max())
        times.append((perf_counter() - start) * 1000)
        ref = records[uid]
        if choice != ref["choice"] or (confidence >= cutoff) != (ref["confidence"] >= cutoff):
            raise ValueError(f"Different route or confidence gate for {uid}")
        if "distribution" in ref:
            np.testing.assert_allclose(y, ref["distribution"], atol=1e-5)
        diffs.append(abs(confidence - ref["confidence"]))
    result = dict(
        runtime=ort.__version__,
        inputs=len(times),
        max_confidence_error=max(diffs),
        load_ms=load_ms,
        first_ms=times[0],
        warm_median_ms=median(times[1:]),
        warm_p95_ms=float(np.percentile(times[1:], 95)),
        sha256=hashlib.sha256((bundle / "owner.onnx").read_bytes()).hexdigest(),
    )
    print(result)
    (out / "export.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    export(*map(Path, sys.argv[1:]))
