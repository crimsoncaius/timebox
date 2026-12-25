"""Compare embedding retrieval, full TS-Ettin scoring and shortlisted scoring offline."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import onnxruntime as ort
from quick_type_embeddings import encoder
from tokenizers import Tokenizer


def decision(directory):
    config = json.loads((directory / "shared-int8.json").read_text())
    heads = config["heads"]
    assert list(heads)[-1] == "task_type" and heads["task_type"] == ["none", "match"]
    temperature = config["validation"]["task_type"]["temperature"]
    tokenizer = Tokenizer.from_file(str(directory / "shared-tokenizer.json"))
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(
        str(directory / "shared-int8.onnx"), options, providers=["CPUExecutionProvider"]
    )

    def score(query, path):
        tokens = tokenizer.encode(f"{query} | category: {path}").ids
        if len(tokens) > 24:
            raise ValueError("Pair exceeds the decision model's 24-token limit")
        ids = np.array([tokens + [50283] * (64 - len(tokens))], dtype=np.int64)
        no, yes = session.run(None, {"ids": ids, "pad_mask": ids != 50283})[0][0, -2:]
        return 1 / (1 + np.exp((float(no) - float(yes)) / temperature))

    return score


def compare(data, encoders, score, include_full=True):
    paths = data["paths"]
    vectors = {
        name: np.stack([embed(p.replace("/", " / ")) for p in paths]) for name, embed in encoders.items()
    }
    score("warmup", paths[0])
    methods = [("full", len(paths))] if include_full else []
    methods.extend((name, limit) for limit in (0, 3) for name in encoders)
    for group, rows in data["groups"].items():
        for name, limit in methods:
            results = []
            for query, expected in rows:
                target = paths.index(expected) if expected is not None else None
                start = perf_counter()
                order = np.arange(len(paths))
                if name != "full":
                    order = np.argsort(-(vectors[name] @ encoders[name](query)))
                if limit:
                    ranked = sorted(((score(query, paths[i]), i) for i in order[:limit]), reverse=True)
                    (best, first), (runner, _) = ranked[:2]
                    choice = first if best > 0.5 else None
                    auto = choice is not None and min(best, 1 - runner) >= 0.83
                else:
                    first = choice = order[0]
                    auto = False
                elapsed = (perf_counter() - start) * 1000
                results.append(
                    [
                        target == first,
                        target in order[:3],
                        target == choice,
                        auto,
                        auto and target == choice,
                        elapsed,
                    ]
                )
            top, recall, correct, accepted, good, _ = np.sum(results, axis=0).astype(int)
            times = np.percentile(np.array(results)[:, -1], [50, 95]).round(2).tolist()
            print(
                group,
                name,
                limit,
                "rank1",
                top,
                "retrieved3",
                recall if name != "full" else "-",
                "correct",
                correct if limit else "-",
                "auto",
                f"{good}/{accepted}" if limit else "-",
                "ms",
                times,
                flush=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("mini", "bge", "ettin"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("datasets", type=Path, nargs="+")
    parser.add_argument("--base", type=Path)
    args = parser.parse_args()
    models = {"mini": encoder(args.mini), "bge": encoder(args.bge, bge=True)}
    if args.base:
        models["base"] = encoder(args.base, bge=True)
    scorer = decision(args.ettin)
    for path in args.datasets:
        compare(json.loads(path.read_text()), models, scorer)
