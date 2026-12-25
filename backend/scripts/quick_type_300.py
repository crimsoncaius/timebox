"""Private 300-query replay. Run from the private data directory."""

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

import numpy as np
from quick_type_compare import decision
from quick_type_embeddings import encoder
from tokenizers import Tokenizer


def grade(name, scores, rows, candidates=None, classify=False):
    hits = dict(single=0, overlap=0, ambiguous=0)
    top3 = accepted = correct = rejected_none = false_none = 0
    for i, (_, targets, group) in enumerate(rows):
        order = np.argsort(-scores[i]) if candidates is None else candidates[i]
        order = order[np.argsort(-scores[i, order])]
        first, second = scores[i, order[:2]]
        hit = order[0] in targets
        if targets:
            hits[group] += int(hit)
            top3 += bool(set(targets).intersection(order[:3]))
        elif first <= 0.5:
            rejected_none += 1
        if classify and first >= 0.83 and second <= 0.17:
            accepted += 1
            correct += int(hit)
            false_none += int(not targets)
    print(name, hits, "total", sum(hits.values()), "top3", top3)
    if classify:
        print(
            "none at 0.5",
            rejected_none,
            "automatic correct/accepted",
            correct,
            accepted,
            "false on none",
            false_none,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("mini", "small", "base"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--ettin", type=Path)
    args = parser.parse_args()
    raw = Path("frozen.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != "81b961f5c53d319fcbbe3eb4dd4a5eaf661203531d50b3872c0470ebe7edd39a":
        raise ValueError("Unexpected benchmark snapshot")
    paths, rows = json.loads(raw)
    catalog = [p.replace("/", " / ") for p in paths]
    tokenizer = Tokenizer.from_file(str(args.base / "tokenizer.json"))
    texts = catalog + [q for q, *_ in rows]
    Path("inputs.json").write_text(json.dumps([[x, tokenizer.encode(x).ids] for x in texts]))
    if args.ettin:
        score = decision(args.ettin)
        with Path("full.jsonl").open("x") as out:
            for q, *_ in rows:
                print(json.dumps([score(q, p) for p in paths]), file=out)
    full = Path("full.jsonl")
    if full.exists():
        pairs = np.array([json.loads(x) for x in full.read_text().splitlines()])
        assert pairs.shape == (300, 43)
        grade("full", pairs, rows, classify=True)
    for name in ("mini", "small", "base"):
        embed = encoder(getattr(args, name), bge=name != "mini")
        vectors = np.stack([embed(x) for x in catalog])
        results = []
        for q, *_ in rows:
            start = perf_counter()
            scores = vectors @ embed(q)
            scores.argmax()
            results.append((scores, (perf_counter() - start) * 1000))
        matrix = np.stack([s for s, _ in results])
        print(name, "Mac ms", np.percentile([t for _, t in results], [50, 95]))
        grade(name, matrix, rows)
        if full.exists():
            grade(name + " + Ettin", pairs, rows, np.argsort(-matrix)[:, :3], True)
    times = []
    for path in sorted(Path(".").glob("phone-*.log")):
        records = [x.split(" ", 3) for x in path.read_text().splitlines() if x.startswith("row ")]
        phone = np.array([json.loads(x[3]) for x in records])
        assert phone.shape == matrix.shape and np.isfinite(phone).all()
        assert np.array_equal(phone.argmax(1), [int(x[2]) for x in records])
        times.extend(float(x[1]) for x in records)
        print(
            path,
            "agreement",
            int((phone.argmax(1) == matrix.argmax(1)).sum()),
            "max delta",
            abs(phone - matrix).max(),
        )
        grade("phone", phone, rows)
        mask = np.array([bool(a) for _, a, _ in rows])
        print(
            "best cosine quartiles by match/no match",
            *[np.percentile(phone[m].max(1), [25, 50, 75]) for m in (mask, ~mask)],
        )
    if times:
        print("phone ms", np.percentile(times, [50, 95, 99]))


if __name__ == "__main__":
    main()
