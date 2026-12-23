"""Replay local-first Q1 routing. Only --live calls paid SubQ on 100 synthetic messages."""

import argparse
import asyncio
import hashlib
import json
import math
import random
from collections import Counter
from pathlib import Path
from statistics import mean, median

from scripts import quick_calibration as study

bench = study.bench
HERE = study.HERE.parent / "selective"
OUT = study.OUT.parent / "q1-selective"
TEMPERATURE = 1.6895054890578995
CLOUD = bench.policies(False)["tracking_only_0.8"]
METRICS = ("confidence", "margin", "certainty")
CUTOFFS = [i / 100 for i in range(100)] + [0.995, 0.999]


def signals(probs):
    best, runner_up = sorted(probs, reverse=True)[:2]
    entropy = -sum(p * math.log(p) for p in probs if p > 0)
    return dict(confidence=best, margin=best - runner_up, certainty=1 - entropy / math.log(len(probs)))


def local_predictions(sets):
    path = study.HERE / "logits.jsonl"
    if (
        hashlib.sha256(path.read_bytes()).hexdigest()
        != "fc014ec2e86c3a0c56376f03ea586e096c248854a53093c83bd51f6be9967755"
    ):
        raise ValueError("Expected frozen local logits")
    logits = {r["id"]: r["targeted_mean"] for r in bench.read_rows(path)}
    rows = [row for group in sets.values() for row in group]
    preds = study.predictions(rows, logits, TEMPERATURE)
    for pred in preds.values():
        pred.update(signals(pred["probabilities"]))
    return preds


def cloud_answers(path, rows, *, exact=False):
    archive = bench.read_rows(path)
    by_id = {p["id"]: p for p in archive}
    expected = {r["visible"] for r in rows}
    if len(archive) != len(by_id) or not expected <= by_id.keys() or (exact and expected != by_id.keys()):
        raise ValueError("Missing, duplicate or unexpected cloud predictions")
    for p in archive:
        bench.validate(p)
    return {uid: by_id[uid] for uid in expected}


def use_cloud(local, metric, cutoff):
    return metric == "cloud" or local[metric] < cutoff


def score(rows, local, snap, metric, cutoff):
    calls = new_wrong = gained = lost = 0
    routes = {}
    for row in rows:
        uid = row["visible"]
        fallback = use_cloud(local[uid], metric, cutoff)
        calls += fallback
        reference = CLOUD(snap[uid])
        choice = reference if fallback else local[uid]["choice"]
        routes[uid] = choice
        allowed = {row["owner"], *row.get("acceptable", [])}
        new_wrong += choice != reference and choice != "clarify" and choice not in allowed
        gained += choice in allowed and reference not in allowed
        lost += reference in allowed and choice not in allowed
    counts = bench.evaluate(rows, routes, lambda choice: choice)
    return dict(
        metric=metric, cutoff=cutoff, calls=calls, new_wrong=new_wrong, gained=gained, lost=lost, **counts
    )


def select(dev, local, snap):
    reference = score(dev, local, snap, "cloud", 0)
    candidates = [score(dev, local, snap, m, c) for m in METRICS for c in CUTOFFS]
    valid = [p for p in candidates if p["new_wrong"] == 0 and p["correct"] >= reference["correct"]]
    # Stable order prefers the simpler metric, then the lower cutoff on ties.
    return min(valid + [reference], key=lambda p: (p["calls"], -p["correct"]))


def challenge_inputs(rows):
    return {r["visible"]: dict(message=r["message"], origin={"page": "quick"}, references={}) for r in rows}


def development(sets, local):
    rows = sets["development"]
    snap = cloud_answers(bench.DIRECTORY / "probabilities.jsonl", rows)
    return select(rows, local, snap)


def paired_interval(rows, local, snap, metric, cutoff):
    # The 200 holdout rows are in five-example families. Resample those together.
    units = Counter()
    for r in rows:
        uid = r["visible"]
        key = r["id"].rsplit("-", 1)[0] if "id" in r else uid
        allowed = {r["owner"], *r.get("acceptable", [])}
        delta = int(local[uid]["choice"] in allowed) - int(CLOUD(snap[uid]) in allowed)
        units[key] += 0 if use_cloud(local[uid], metric, cutoff) else delta
    rng = random.Random(211)
    changes = list(units.values())
    samples = sorted(sum(rng.choices(changes, k=len(changes))) for _ in range(10000))
    return [samples[i] / len(rows) for i in (249, 9749)]


def timings(local, snap, metric, cutoff):
    warm = json.loads((study.HERE / "export.json").read_text())["warm_median_ms"]
    cloud = [p["ms"] for p in snap.values()]
    if not all(math.isfinite(t) and t > 0 for t in cloud):
        raise ValueError("Invalid reference time")
    sequential = [warm + (p["ms"] if use_cloud(local[k], metric, cutoff) else 0) for k, p in snap.items()]

    def stats(times):
        return dict(
            mean=mean(times), median=median(times), p95=sorted(times)[math.ceil(0.95 * len(times)) - 1]
        )

    return dict(cloud=stats(cloud), estimated_hybrid=stats(sequential), warm_local=warm)


def report(sets, local, chosen, challenge):
    if chosen != json.loads((HERE / "selection.json").read_text()):
        raise ValueError("Development selection changed")
    metric, cutoff = chosen["metric"], chosen["cutoff"]
    paths = {
        "development": bench.DIRECTORY / "probabilities.jsonl",
        "holdout": bench.DIRECTORY / "holdout.jsonl",
        "previous": study.local.HERE / "snap.jsonl",
        "challenge": challenge,
    }
    policies = {
        "local": ("confidence", 0),
        "snap": ("cloud", 0),
        "selected": (metric, cutoff),
        **{f"confidence_{c}": ("confidence", c) for c in (0.90, 0.95, 0.99)},
    }
    snap = {}
    for name, rows in sets.items():
        snap.update(cloud_answers(paths[name], rows, exact=name in ("previous", "challenge")))
    tests = sets["holdout"] + sets["previous"] + sets["challenge"]
    results = {}
    for name, rows in {**sets, "combined": tests}.items():
        scores = {key: score(rows, local, snap, *rule) for key, rule in policies.items()}
        if name in ("holdout", "previous", "challenge"):
            scores["selected"]["paired_95"] = paired_interval(rows, local, snap, metric, cutoff)
        results[name] = scores
    challenge_snap = {r["visible"]: snap[r["visible"]] for r in sets["challenge"]}
    results["challenge_ms"] = timings(local, challenge_snap, metric, cutoff)
    results["conservative_ms"] = timings(local, challenge_snap, "confidence", 0.99)
    results["by_owner"] = {
        owner: score([r for r in tests if r["owner"] == owner], local, snap, metric, cutoff)
        for owner in study.LABELS
    }
    results["confidence_curve"] = [score(tests, local, snap, "confidence", c) for c in CUTOFFS]
    results["changes"] = []
    for row in tests:
        uid = row["visible"]
        pred = local[uid]
        reference = CLOUD(snap[uid])
        if not use_cloud(pred, metric, cutoff) and pred["choice"] != reference:
            results["changes"].append(
                dict(
                    message=row["message"],
                    expected=row["owner"],
                    local=pred["choice"],
                    cloud=reference,
                    score=pred[metric],
                )
            )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--live", action="store_true")
    group.add_argument("--select", action="store_true")
    group.add_argument("--answers", type=Path, default=HERE / "snap.jsonl")
    args = parser.parse_args()
    sets = study.datasets()
    local = local_predictions(sets)
    chosen = development(sets, local)
    if args.select:
        print(json.dumps(chosen, indent=2))
    elif args.live:
        asyncio.run(bench.collect(challenge_inputs(sets["challenge"]), OUT / "snap.jsonl", timed_serial=True))
    else:
        print(json.dumps(report(sets, local, chosen, args.answers), indent=2))
