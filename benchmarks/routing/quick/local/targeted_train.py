"""Train the three targeted Q1 heads on cached features and new contrast examples."""

import csv
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from features import HERE, TOPICS, encoder, norm
from fit import fit

STUDY = HERE / "targeted"


def contrasts():
    rng = random.Random(334)
    times = ["six", "4 pm", "9:20", "noon", "eight thirty", "11", "5 am", "midnight"]
    durations = [
        "15 minutes",
        "2 hours",
        "an hour",
        "a minute",
        "30 seconds",
        "10 min",
        "half an hour",
        "90s",
    ]
    for line in (STUDY / "train.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        owner, *templates = line.split(" | ")
        for template in templates:
            tokens = template.split()
            for i in range(8 if set(tokens) & {"X", "T", "D"} else 1):
                a, b = rng.sample(TOPICS, 2)
                values = dict(X=a, Y=b, T=times[i], D=durations[i])
                yield " ".join(values.get(word, word) for word in tokens), owner


def prepare(root, base, out):
    raw = (base / "train.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != "b396c82a02a29c94446c882b3248a6625bcfb936de90affab9945519deef53e5":
        raise ValueError("Expected original local training data")
    records = json.loads(raw)
    blocked = {norm(text) for text, _, _ in records}
    for split in ("development", "holdout"):
        blocked.update(
            norm(json.loads(s)["message"]) for s in (HERE.parent / f"{split}.jsonl").read_text().splitlines()
        )
    with (HERE.parent / "context.csv").open() as stream:
        blocked.update(norm(row["message"]) for row in csv.DictReader(stream))
    blocked.update(norm(s.split("|")[1]) for s in (HERE / "fresh.psv").read_text().splitlines())
    blocked.update(norm(s.split("|")[1]) for s in (STUDY / "challenge.psv").read_text().splitlines())
    extra = []
    for text, label in contrasts():
        if norm(text) not in blocked:
            blocked.add(norm(text))
            extra.append((text, label, None))
    print(len(extra), Counter(r[1] for r in extra), flush=True)
    encode = encoder(root)
    x, mask = zip(*(encode(text) for text, _, _ in extra), strict=True)
    n = len(records)
    out.mkdir(exist_ok=True, parents=True)
    with np.load(base / "cache.npz") as cache:

        def insert(key, new):
            original = cache[key]
            return np.concatenate((original[:n], new, original[n:]))

        np.savez(out / "cache.npz", x=insert("x", x), mask=insert("mask", mask))
    (out / "train.json").write_text(json.dumps(records + extra))


if __name__ == "__main__":
    root, base, out = map(Path, sys.argv[1:])
    prepare(root, base, out)
    fit(out, ("token",))
