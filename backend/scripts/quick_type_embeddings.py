"""Offline cosine retrieval against a precomputed Task Type catalog."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


def encoder(directory, *, bge=False):
    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    tokenizer.no_padding()
    tokenizer.enable_truncation(max_length=256)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    filename = "model_quantized.onnx" if bge else "model_quint8_avx2.onnx"
    session = ort.InferenceSession(str(directory / filename), options, providers=["CPUExecutionProvider"])

    def embed(text):
        ids = np.asarray([tokenizer.encode(text).ids], dtype=np.int64)
        hidden = session.run(
            None,
            {"input_ids": ids, "attention_mask": np.ones_like(ids), "token_type_ids": np.zeros_like(ids)},
        )[0]
        vector = hidden[0, 0] if bge else hidden[0].mean(axis=0)
        return vector / np.linalg.norm(vector)

    return embed


def benchmark(data, embed):
    paths = data["paths"]
    if len(set(paths)) != len(paths) or len(paths) < 2 or "unspecified" in paths:
        raise ValueError("Supply distinct real categories, excluding unspecified")
    vectors = np.stack([embed(path.replace("/", " / ")) for path in paths])
    for group, cases in data["groups"].items():
        results = []
        for query, expected in cases:
            if expected is not None and expected not in paths:
                raise ValueError("Unknown target")
            start = perf_counter()
            scores = vectors @ embed(query)
            order = np.argsort(-scores)
            elapsed = (perf_counter() - start) * 1000
            first, second = order[:2]
            accepted = scores[first] >= 0.45 and scores[first] - scores[second] >= 0.05
            rank = next((i for i, j in enumerate(order, 1) if paths[j] == expected), None)
            results.append((rank, accepted, elapsed))
        ranks = [r for r, _, _ in results if r is not None]
        accepted_ranks = [r for r, accepted, _ in results if accepted]
        print(
            group,
            dict(
                total=len(results),
                matched=len(ranks),
                top1=ranks.count(1),
                top3=sum(r <= 3 for r in ranks),
                accepted=len(accepted_ranks),
                correct_accepted=accepted_ranks.count(1),
                false_accept_none=accepted_ranks.count(None),
                median_p95_ms=np.percentile([t for _, _, t in results], [50, 95]).round(2).tolist(),
            ),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("dataset", type=Path)
    args = parser.parse_args()
    benchmark(json.loads(args.dataset.read_text()), encoder(args.model))
