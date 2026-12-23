"""Replay the three frozen Quick owner policies. Only --live calls paid SubQ."""

import argparse
import asyncio
import hashlib
import json
import random
from collections import Counter
from itertools import combinations
from pathlib import Path

from scripts import quick_fallback as study

CANDIDATES = ("winner", "tracking_only_0.8", "tracking_gap_0.7")
REFERENCE = "below_0.8_continue"
DIGESTS = {
    "holdout.jsonl": "6f2a43daa9ebbe32a0c4c62f09ce4033baa566c87f17c97657dbf87a23f33bfb",
    "context.csv": "1fea685c6ac3e0c8a3c9f56f6e636a9adcdd818b026b8c69862256b79832d509",
}


def frozen_inputs():
    if study.SIGNATURE != "d651d2bc6c55a3c8":
        raise ValueError("Model or prompt changed")
    for name, digest in DIGESTS.items():
        if hashlib.sha256((study.ROOT / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Changed fixture: {name}")
    inputs, rows = study.matrix("holdout")
    if len(inputs) != 236 or len(rows) != 236 or inputs.keys() & study.matrix()[0].keys():
        raise ValueError("Unexpected input count or development overlap")
    return inputs, rows


def paired(rows, predictions, before, after):
    gains = Counter()
    counts = Counter()
    for row in rows:
        p = predictions[row["visible"]]
        allowed = {row["owner"], *row.get("acceptable", [])}
        change = int(after(p) in allowed) - int(before(p) in allowed)
        gains[row["id"].rsplit("-", 1)[0]] += change
        counts.update(corrected=change > 0, lost=change < 0, changed=before(p) != after(p))
    rng = random.Random(42)
    values = list(gains.values())
    draws = sorted(sum(rng.choices(values, k=len(values))) / len(rows) for _ in range(10000))
    return dict(counts, delta=sum(values) / len(rows), bootstrap_95=[draws[249], draws[9749]])


def summarize(inputs, rows, data):
    predictions = {r["id"]: r for r in data}
    if len(data) != len(inputs) or predictions.keys() != inputs.keys():
        raise ValueError("Expected one answer per holdout state")
    for row in data:
        study.validate(row)
    rules = study.policies(True)
    groups = {k: [r for r in rows if r["scenario"] == k] for k in ("holdout", "idle", "related", "unrelated")}
    primary = groups["holdout"]
    result = {
        k: {name: study.evaluate(group, predictions, rules[name]) for name in (*CANDIDATES, REFERENCE)}
        for k, group in groups.items()
    }
    result["paired"] = {
        a + " -> " + b: paired(primary, predictions, rules[a], rules[b])
        for a, b in combinations(CANDIDATES, 2)
    }
    result["expected"] = Counter(r["owner"] for r in primary)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--answers", type=Path, default=study.DIRECTORY / "holdout.jsonl")
    args = parser.parse_args()
    inputs, rows = frozen_inputs()
    if args.live:
        asyncio.run(study.collect(inputs, study.OUT / "holdout.jsonl"))
        return
    print(json.dumps(summarize(inputs, rows, study.read_rows(args.answers)), indent=2))


if __name__ == "__main__":
    main()
