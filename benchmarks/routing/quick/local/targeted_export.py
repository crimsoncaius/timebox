"""Export the calibrated ensemble as one ONNX graph with a shared encoder."""

import json
import sys
from pathlib import Path

import torch
from export import bundle_and_verify
from targeted_predict import Heads


class Calibrated(torch.nn.Module):
    def __init__(self, heads, temperature):
        super().__init__()
        self.heads = heads
        self.temperature = temperature

    def forward(self, x, mask):
        return self.heads(x, mask) / self.temperature


def export(root, out):
    study = json.loads((out / "report.json").read_text())["targeted_mean"]
    temp, cutoff = study["temperature"], study["cutoff"]
    heads = Heads(out)
    records = {}
    for row in map(json.loads, (out / "logits.jsonl").read_text().splitlines()):
        probs = (torch.tensor(row["targeted_mean"], dtype=torch.float64) / temp).softmax(0)
        records[row["id"]] = dict(
            choice=heads.labels[int(probs.argmax())],
            confidence=float(probs.max()),
            distribution=probs.tolist(),
        )
    note = f"Scores include temperature scaling (T={temp}). The experimental policy asks below {cutoff} or when clarify wins."
    bundle_and_verify(root, out, Calibrated(heads, temp), heads.labels, records, cutoff, note)
    (out / "bundle/policy.json").write_text(json.dumps(dict(temperature_applied=temp, clarify_below=cutoff)))


if __name__ == "__main__":
    export(*map(Path, sys.argv[1:]))
