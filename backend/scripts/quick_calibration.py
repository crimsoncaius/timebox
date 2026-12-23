"""Offline Q1 calibration and targeted training replay. Uses archived SubQ responses only."""

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

from scripts import quick_local as local

bench = local.benchmark
HERE = local.HERE / "targeted"
OUT = local.OUT.parent / "q1-targeted"
MODELS = ("original_29", "targeted_29", "original_mean", "targeted_mean")
LABELS = sorted(bench.CHOICES)


def datasets():
    local.frozen_inputs()
    if (
        hashlib.sha256((local.HERE.parent / "development.jsonl").read_bytes()).hexdigest()
        != "fcfd9c4820c498401412ef1fa458a0cc667be941e949d5644abfb61222c1ad75"
    ):
        raise ValueError("Changed development set")
    sets = {}
    for name in ("development", "holdout"):
        sets[name] = [r for r in bench.matrix(name)[1] if r["scenario"] == name]
    sets["previous"] = local.fresh()[1]
    raw = (HERE / "challenge.psv").read_bytes()
    if hashlib.sha256(raw).hexdigest() != "e468ec25f09d6307051f14c8d8cd6f2cb72de35866ddb3e5c7823ef11d981c8e":
        raise ValueError("Changed challenge")
    sets["challenge"] = []
    for line in raw.decode().splitlines():
        owner, message = line.split("|")
        uid = bench.key(dict(origin={"page": "quick"}, references={}, message=message))
        sets["challenge"].append(dict(owner=owner, message=message, visible=uid))
    return sets


def export():
    def norm(t):
        return " ".join(re.findall(r"\w+", t.casefold()))

    train = (OUT / "train.json").read_bytes()
    if (
        hashlib.sha256(train).hexdigest()
        != "d9126da6d5db11568220eca55eadcfd8ff80ba64d33dcf467356cecf27e335cd"
    ):
        raise ValueError("Unexpected targeted training corpus")
    training = {norm(t) for t, _, _ in json.loads(train)}
    messages = {}
    for rows in datasets().values():
        for row in rows:
            text = row["message"]
            if norm(text) in training:
                raise ValueError("Training overlap")
            messages[row["visible"]] = text
    (OUT / "messages.json").write_text(json.dumps(messages, sort_keys=True))


def probabilities(logits, temperature):
    peak = max(logits)
    weights = [math.exp((x - peak) / temperature) for x in logits]
    total = sum(weights)
    return [w / total for w in weights]


def temperature_fit(examples):
    # Cross-entropy is convex in inverse temperature. Bisect its derivative.
    low, high = 0.05, 5.0
    for _ in range(35):
        beta = (low + high) / 2
        gradient = 0
        for logits, target in examples:
            p = probabilities(logits, 1 / beta)
            gradient += sum(x * w for x, w in zip(logits, p, strict=True)) - logits[target]
        if gradient > 0:
            high = beta
        else:
            low = beta
    return 2 / (low + high)


def predictions(rows, logits, temperature):
    result = {}
    for r in rows:
        uid = r["visible"]
        p = probabilities(logits[uid], temperature)
        result[uid] = dict(choice=LABELS[p.index(max(p))], confidence=max(p), probabilities=p)
    return result


def calibration(rows, preds):
    loss = brier = 0
    bins = [0.0] * 10
    for row in rows:
        p = preds[row["visible"]]
        target = LABELS.index(row["owner"])
        probs = p["probabilities"]
        loss -= math.log(max(1e-300, probs[target]))
        brier += sum((v - (i == target)) ** 2 for i, v in enumerate(probs))
        bins[min(9, int(p["confidence"] * 10))] += p["confidence"] - (p["choice"] == row["owner"])
    return dict(nll=loss / len(rows), brier=brier / len(rows), ece=sum(map(abs, bins)) / len(rows))


def cutoff_for(preds, questions):
    # A clarification winner is never overridden. Use the gap midpoint to avoid rounding ties.
    scores = sorted(p["confidence"] for p in preds.values() if p["choice"] != "clarify")
    additional = questions - (len(preds) - len(scores))
    if additional <= 0:
        return 0.0
    if additional >= len(scores):
        return 1.0
    return (scores[additional - 1] + scores[additional]) / 2


def gate(cutoff):
    return lambda p: "clarify" if p["confidence"] < cutoff else p["choice"]


def compare(sets, logits, snap):
    dev = sets["development"]
    examples = [(logits[r["visible"]], LABELS.index(r["owner"])) for r in dev]
    temp = temperature_fit(examples)
    cutoff = cutoff_for(predictions(dev, logits, temp), snap["development"]["questions"])
    unscaled_cutoff = cutoff_for(predictions(dev, logits, 1.0), snap["development"]["questions"])
    results = {}
    tracking = bench.policies(False)["tracking_only_0.8"]
    for split, rows in sets.items():
        raw = predictions(rows, logits, 1.0)
        scaled = predictions(rows, logits, temp)
        result = {
            "raw": bench.evaluate(rows, raw, gate(0)),
            "preferred_hits": {
                owner: sum(r["owner"] == owner == raw[r["visible"]]["choice"] for r in rows)
                for owner in LABELS
            },
            "tracking_only_unscaled": bench.evaluate(rows, raw, tracking),
            "tracking_only_scaled": bench.evaluate(rows, scaled, tracking),
            "before": calibration(rows, raw),
            "after": calibration(rows, scaled),
            "unscaled": bench.evaluate(rows, raw, gate(unscaled_cutoff)),
            "fixed": bench.evaluate(rows, scaled, gate(cutoff)),
        }
        if split in snap:
            matched = cutoff_for(scaled, snap[split]["questions"])
            result["matched"] = bench.evaluate(rows, scaled, gate(matched))
        results[split] = result
    return dict(temperature=temp, cutoff=cutoff, unscaled_cutoff=unscaled_cutoff, scores=results)


def report(folder=HERE):
    sets = datasets()
    records = bench.read_rows(folder / "logits.jsonl")
    expected = {r["visible"] for rows in sets.values() for r in rows}
    if {r["id"] for r in records} != expected or len(records) != len(expected):
        raise ValueError("Expected exactly one logit vector per message and model")
    for record in records:
        for model in MODELS:
            vector = record[model]
            if len(vector) != len(LABELS) or not all(math.isfinite(x) for x in vector):
                raise ValueError("Invalid owner logits")
    snap = {}
    for split, path in (
        ("development", bench.DIRECTORY / "probabilities.jsonl"),
        ("holdout", bench.DIRECTORY / "holdout.jsonl"),
        ("previous", local.HERE / "snap.jsonl"),
    ):
        answers = bench.read_rows(path)
        for p in answers:
            bench.validate(p)
        snap[split] = bench.evaluate(
            sets[split], {p["id"]: p for p in answers}, bench.policies(False)["tracking_only_0.8"]
        )
    result = {"snap": snap}
    for model in MODELS:
        logits = {r["id"]: r[model] for r in records}
        result[model] = compare(sets, logits, snap)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--export", action="store_true")
    group.add_argument("--answers", type=Path, default=HERE)
    args = parser.parse_args()
    if args.export:
        export()
    else:
        print(json.dumps(report(args.answers), indent=2))
