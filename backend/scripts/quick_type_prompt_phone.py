"""Export paired, interleaved prompt trials and verify actual Android results."""

import argparse
import json
from pathlib import Path

import numpy as np
from quick_type_prompts import FINAL, TRAIN, load, spec, state


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("study", type=Path)
    cli.add_argument("--export", action="store_true")
    args = cli.parse_args()
    root = args.root.resolve()
    winner = json.loads((args.study / "selection.json").read_text())["winner"]
    names = ["baseline", winner]
    paths, rows = load(root / "lab/final.json", FINAL)
    if args.export:
        from dinah import DinahONNX

        model = DinahONNX.from_pretrained(root / "ts", threads=1)
        training = load(root / "lab/training.json", TRAIN)
        assert list(training) == paths + ["unspecified"]
        descriptions = (
            (root / "lab/criteria.txt").read_text().splitlines()
            if winner.startswith("gloss") or winner == "description"
            else None
        )
        variants = [spec(name, training, descriptions) for name in names]
        requests = []
        for query, *_ in rows:
            for prompt, field, options in variants:
                ids, pos = model._encode(prompt, state(field, query), options)
                batch = model._batch([(ids, pos, 1)])
                requests.append([batch["ids"][0].tolist(), pos])
        Path("questions.json").write_text(json.dumps(requests))
        return
    log = np.loadtxt("choice.log")
    assert log.shape == (len(rows) * 2, 3) and np.array_equal(log[:, 0], np.arange(len(log)))
    for j, name in enumerate(names):
        ref = json.loads((args.study / "test" / f"{name}.json").read_text())
        pred = log[j::2, 2].astype(int)
        correct = sum(int(y in (labels or [len(paths)])) for y, (_, labels) in zip(pred, rows, strict=True))
        print(
            name,
            "correct",
            correct,
            "host agreement",
            int((pred == np.array(ref)[:, 1]).sum()),
            "ms",
            np.percentile(log[j::2, 1], [50, 95, 99]).round(2),
        )


if __name__ == "__main__":
    main()
