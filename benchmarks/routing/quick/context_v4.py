"""Host CPU v4 control or exploratory serialized-context predictions from blinded JSONL."""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


def render(state):
    fields = [state["message"]]
    if "current_activity" in state:
        fields.append("Timer: " + (state["current_activity"] or {"label": "idle"})["label"])
    for key, done in (("habits", "completed_today"), ("tasks", "completed")):
        if key in state:
            names = [row["label"] + (" done" if row[done] else " open") for row in state[key]]
            fields.append(key + ": " + (", ".join(names) or "none"))
    return " | ".join(fields)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--blind", action="store_true")
    args = parser.parse_args()
    if ort.__version__ != "1.23.2":
        parser.error("Use onnxruntime==1.23.2 to reproduce the S23 owner predictions")
    root = args.directory
    meta = json.loads((root / "shared-int8.json").read_text())
    labels = meta["heads"]["owner"]
    start = 0
    for head, classes in meta["heads"].items():
        if head == "owner":
            break
        start += len(classes)
    temperature = meta["validation"]["owner"]["temperature"]
    before = time.perf_counter()
    tokenizer = Tokenizer.from_file(str(root / "shared-tokenizer.json"))
    tokenizer.no_padding()
    tokenizer.no_truncation()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    model = ort.InferenceSession(str(root / "shared-int8.onnx"), options, providers=["CPUExecutionProvider"])
    print(f"load_ms={(time.perf_counter() - before) * 1000:.2f}", file=sys.stderr)
    cache = {}
    for line in sys.stdin:
        row = json.loads(line)
        state = row["state"]
        text = state["message"] if args.blind else render(state)
        if text not in cache:
            before = time.perf_counter()
            ids = [50281, *tokenizer.encode(text, add_special_tokens=False).ids, 50282]
            if len(ids) > 64:
                raise ValueError("Input exceeds v4 host tensor width")
            x = np.array([ids + [50283] * (64 - len(ids))], dtype=np.int64)
            scores = model.run(None, {"ids": x, "pad_mask": x != 50283})[0][0]
            logits = scores[start : start + len(labels)].astype(float) / temperature
            weights = np.exp(logits - logits.max())
            cache[text] = dict(
                choice=labels[int(logits.argmax())],
                confidence=float(weights.max() / weights.sum()),
                inference_ms=1000 * (time.perf_counter() - before),
                tokens=len(ids),
            )
        print(json.dumps(dict(id=row["id"], **cache[text])))


if __name__ == "__main__":
    main()
