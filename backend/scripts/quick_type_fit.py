"""Train and evaluate a personal Task Type head for a frozen BGE Base encoder."""

import argparse
import hashlib
import json
import re
import struct
from pathlib import Path

import numpy as np
from quick_type_embeddings import encoder
from tokenizers import Tokenizer

MODEL_SHA = "c9729cc84cbd0e9fecc759505d2be65916c9fe05222d7ea26c65fcb3382af38d"
TOKENIZER_SHA = "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"
MARGIN = 0.10
SIMILARITY = 0.54
NEIGHBOR_WEIGHT = 0.25


def unit(x):
    return x / np.linalg.norm(x, axis=-1, keepdims=True).clip(min=1e-8)


def train(x, labels, n):
    """Blend a ridge classifier with class centroids and local neighbors."""
    center = 0.5 * x.mean(0)
    support = unit(x - center)
    y = np.eye(n)[labels]
    ridge = np.linalg.solve(support.T @ support + 0.3 * np.eye(x.shape[1]), support.T @ y)
    weights = ridge.T + 0.2 * unit(y.T @ support)
    return center, weights.astype(np.float32), support


def classify(query, model, labels):
    center, weights, support = model
    q = unit(query - center)
    similarities = q @ support.T
    nearest = np.stack([similarities[:, labels == i].max(1) for i in range(len(weights))], axis=1)
    scores = q @ weights.T + NEIGHBOR_WEIGHT * nearest
    order = np.argsort(-scores, axis=1)
    best = order[:, 0]
    lead = np.take_along_axis(scores, order[:, :2], axis=1)
    accept = (
        (best != len(weights) - 1)
        & (lead[:, 0] - lead[:, 1] >= MARGIN)
        & (nearest[np.arange(len(q)), best] >= SIMILARITY)
    )
    return order, accept


def export(file, names, model, labels):
    center, weights, support = model
    with file.open("wb") as f:
        f.write(
            struct.pack(">4siifff", b"QTC1", len(names), len(center), NEIGHBOR_WEIGHT, MARGIN, SIMILARITY)
        )
        f.write(center.astype(">f4").tobytes())
        for i, path in enumerate(names):
            name = path.encode()
            rows = support[labels == i]
            f.write(struct.pack(">i", len(name)) + name + struct.pack(">i", len(rows)))
            f.write(weights[i].astype(">f4").tobytes())
            f.write(rows.astype(">f4").tobytes())


def metrics(cases, order, accepted, none):
    truth = [t or [none] for _, t, *_ in cases]
    correct = np.array([i in t for i, t in zip(order[:, 0], truth, strict=True)])
    top3 = sum(bool(set(a[:3]).intersection(t)) for a, t in zip(order, truth, strict=True))
    negative = np.array([t == [none] for t in truth])
    print(
        dict(
            n=len(truth),
            correct=int(correct.sum()),
            top3=top3,
            accepted=int(accepted.sum()),
            accepted_correct=int(correct[accepted].sum()),
            none=int(negative.sum()),
            none_correct=int(correct[negative].sum()),
            none_accepted=int(accepted[negative].sum()),
        )
    )


def verify_split(cases, training):
    def key(text):
        return " ".join(re.findall(r"\w+", text.casefold()))

    examples = {key(s) for group in training.values() for s in group}
    queries = [key(s) for s, *_ in cases]
    if len(set(queries)) != len(queries) or examples.intersection(queries):
        raise ValueError("Duplicate query or overlap with training")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("datasets", type=Path, nargs="+")
    args = cli.parse_args()
    root = args.directory
    for file, expected in [("model_quantized.onnx", MODEL_SHA), ("tokenizer.json", TOKENIZER_SHA)]:
        with (root / file).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError(f"Encoder asset mismatch: {file}")
    training = json.loads((root / "training.json").read_text())
    names = list(training)
    if (
        not 2 <= len(names) <= 255
        or names[-1] != "unspecified"
        or any(not group for group in training.values())
    ):
        raise ValueError("Supply labeled examples, ending with unspecified")
    datasets = [(file, json.loads(file.read_text())) for file in args.datasets]
    for _, (paths, _) in datasets:
        if paths != names[:-1]:
            raise ValueError("Catalog order differs from training data")
    verify_split([row for _, (_, rows) in datasets for row in rows], training)
    embed = encoder(root, bge=True)
    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    x, labels = [], []
    for i, (name, examples) in enumerate(training.items()):
        for s in ([name.replace("/", " / ")] if i < len(names) - 1 else []) + examples:
            x.append(embed(s))
            labels.append(i)
    labels = np.array(labels)
    model = train(np.stack(x), labels, len(names))
    export(root / "classifier.bin", names, model, labels)
    print(len(x), "vectors", hashlib.sha256((root / "classifier.bin").read_bytes()).hexdigest())
    test = []
    catalog = np.stack([embed(p.replace("/", " / ")) for p in names[:-1]])
    for file, (_, cases) in datasets:
        q = np.stack([embed(s) for s, *_ in cases])
        baseline = q @ catalog.T
        print(file.stem, "paths only")
        metrics(cases, np.argsort(-baseline, axis=1), np.ones(len(q), bool), len(catalog))
        order, accepted = classify(q, model, labels)
        print(file.stem, "fitted")
        metrics(cases, order, accepted, len(catalog))
        for (s, *_), rank, ok in zip(cases, order, accepted, strict=True):
            test.append([s, tokenizer.encode(s).ids, rank[:3].tolist(), bool(ok)])
    (root / "queries.json").write_text(json.dumps(test))


if __name__ == "__main__":
    main()
