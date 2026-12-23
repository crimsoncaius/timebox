"""Replay Quick owner fallback policies. Only --live makes billable SubQ requests."""

import argparse
import asyncio
import json
import math
from collections import Counter
from pathlib import Path
from time import perf_counter

import httpx

from app.ai import decisions, providers
from scripts.quick_candidates import CHOICES, OUT, PROMPT, key, matrix
from scripts.quick_owner_benchmark import ROOT, read_rows

DIRECTORY = ROOT / "fallback"
QUESTIONS = {"owner": (PROMPT, CHOICES)}
SIGNATURE = key(decisions.payload({}, QUESTIONS))


def validate(row):
    if row.get("contract") != SIGNATURE or not decisions.usable({"type": "choice", **row}, CHOICES):
        raise ValueError("Invalid owner answer or prompt signature")
    probs = row["probabilities"]
    if (
        not isinstance(probs, dict)
        or set(probs) != set(CHOICES)
        or probs[row["choice"]] != max(probs.values())
        or any(type(v) not in (float, int) or not 0 <= v <= 1 for v in probs.values())
        or not math.isclose(sum(probs.values()), 1, abs_tol=1e-4)
    ):
        raise ValueError("Invalid owner distribution")


async def collect(inputs, path, *, timed_serial=False):
    if not providers.decisions_ready():
        raise ValueError("SubQ key required")
    done = read_rows(path) if path.exists() else []
    for row in done:
        validate(row)
    seen = {p["id"] for p in done}
    if len(seen) != len(done) or seen - inputs.keys():
        raise ValueError("Unexpected or duplicate input ID")
    gate = asyncio.Semaphore(1 if timed_serial else 4)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as out:

        async def fetch(uid, state):
            async with gate:
                try:
                    started = perf_counter()
                    data = await decisions.send(
                        dict(decisions.payload(state, QUESTIONS), store=False), timeout=3
                    )
                    answer = data["answers"]["owner"]
                    if answer.get("type") != "choice":
                        return
                    row = dict(
                        id=uid,
                        contract=SIGNATURE,
                        choice=answer["choice"],
                        confidence=answer["confidence"],
                        probabilities=answer["probabilities"],
                    )
                    if timed_serial:
                        row["ms"] = (perf_counter() - started) * 1000
                    validate(row)
                except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
                    return
                print(json.dumps(row), file=out, flush=True)

        await asyncio.gather(*(fetch(uid, state) for uid, state in inputs.items() if uid not in seen))
    count = len(read_rows(path))
    if count != len(inputs):
        raise RuntimeError(f"Collected {count}/{len(inputs)} valid answers. Rerun to resume.")
    print("Valid answers", count)


def margin(p):
    first, second = sorted(p["probabilities"].values(), reverse=True)[:2]
    return first - second


def evaluate(rows, predictions, route):
    counts = Counter()
    for row in rows:
        p = predictions[row["visible"]]
        dest = route(p)
        ok = dest in {row["owner"], *row.get("acceptable", [])}
        ask = dest == "clarify"
        counts.update(
            count=1,
            correct=ok,
            wrong_route=not ok and not ask,
            extra_question=not ok and ask,
            questions=ask,
            wrong_tracking=not ok and dest == "continue",
            missed_tracking=not ok and row["owner"] == "continue",
        )
    return dict(counts)


def tracking_gap(p, cutoff):
    return "clarify" if p["choice"] == "continue" and margin(p) < cutoff else p["choice"]


def specialist_second(p):
    # Exploratory only. Check the cost of replacing a close clarification with a specialist.
    if p["choice"] == "clarify" and margin(p) <= 0.1:
        probs = p["probabilities"]
        second = sorted(probs, key=probs.get, reverse=True)[1]
        if second not in {"continue", "internal", "clarify"}:
            return second
    return tracking_gap(p, 0.7)


def policies(distribution):
    rules = {"winner": lambda p: p["choice"]}
    for threshold in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
        for fallback in ("continue", "internal", "clarify"):
            rules[f"below_{threshold}_{fallback}"] = lambda p, t=threshold, f=fallback: (
                p["choice"] if p["confidence"] >= t else f
            )
        rules[f"tracking_only_{threshold}"] = lambda p, t=threshold: (
            "clarify" if p["choice"] == "continue" and p["confidence"] < t else p["choice"]
        )
    if distribution:
        rules["specialist_second"] = specialist_second
        for threshold in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
            rules[f"tracking_gap_{threshold}"] = lambda p, t=threshold: tracking_gap(p, t)
        for threshold in (0.05, 0.10, 0.15, 0.20, 0.25):
            rules[f"margin_{threshold}"] = lambda p, t=threshold: "clarify" if margin(p) < t else p["choice"]
            rules[f"tracking_clarification_mass_{threshold}"] = lambda p, t=threshold: (
                "clarify" if p["choice"] == "continue" and p["probabilities"]["clarify"] >= t else p["choice"]
            )
    return rules


def matched_budget(rows, predictions):
    # Same number of *additional* questions. No use of target labels to rank requests.
    metrics = {
        "confidence": lambda p: p["confidence"],
        "top_probability": lambda p: max(p["probabilities"].values()),
        "margin": margin,
        "clarification_mass": lambda p: -p["probabilities"]["clarify"],
    }
    report = {}
    for scope in ("all", "tracking"):
        candidates = [
            predictions[r["visible"]]
            for r in rows
            if predictions[r["visible"]]["choice"] != "clarify"
            and (scope == "all" or predictions[r["visible"]]["choice"] == "continue")
        ]
        for n in (8, 18, 30):
            scores = {}
            for name, metric in metrics.items():
                ordered = sorted(candidates, key=lambda p: (metric(p), p["id"]))
                ask = {p["id"] for p in ordered[:n]}
                scores[name] = evaluate(
                    rows, predictions, lambda p, ids=ask: "clarify" if p["id"] in ids else p["choice"]
                )
            report[f"{scope}_{n}"] = scores
    return report


def cross_validate(rows, predictions):
    # Leave out an entire five-message family. Never fit a cutoff using its own outcomes.
    families = {r["id"].rsplit("-", 1)[0] for r in rows}
    scores = {}
    for cost in (1, 2, 5):
        for by_owner in (False, True):
            totals = Counter()
            for family in sorted(families):
                train = [r for r in rows if r["id"].rsplit("-", 1)[0] != family]
                test = [r for r in rows if r["id"].rsplit("-", 1)[0] == family]

                def fit(sample, weight=cost):
                    def loss(t):
                        result = evaluate(
                            sample, predictions, lambda p: p["choice"] if p["confidence"] >= t else "clarify"
                        )
                        return result["wrong_route"] * weight + result["extra_question"]

                    return min([0, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95], key=loss)

                thresholds = {"default": fit(train)}
                if by_owner:
                    for owner in {predictions[r["visible"]]["choice"] for r in test}:
                        group = [r for r in train if predictions[r["visible"]]["choice"] == owner]
                        if len(group) >= 15:
                            thresholds[owner] = fit(group)

                def route(p, limits=thresholds):
                    cutoff = limits.get(p["choice"], limits["default"])
                    return p["choice"] if p["confidence"] >= cutoff else "clarify"

                totals.update(evaluate(test, predictions, route))
            scores[f"{'per_owner' if by_owner else 'global'}_cost_{cost}"] = dict(totals)
    return scores


def summarize(inputs, rows, data, distribution):
    pred = {p["id"]: p for p in data}
    if len(pred) != len(data) or pred.keys() != inputs.keys():
        raise ValueError("Expected one response per state")
    if distribution:
        for p in data:
            validate(p)
    dev = [r for r in rows if r["scenario"] == "development"]
    groups = {
        kind: [r for r in rows if r["scenario"] == kind]
        for kind in ("development", "idle", "related", "unrelated")
    }
    report = {
        kind: {name: evaluate(group, pred, route) for name, route in policies(distribution).items()}
        for kind, group in groups.items()
    }
    report["cross_validation"] = cross_validate(dev, pred)
    if distribution:
        report["matched_budget"] = matched_budget(dev, pred)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--snap", type=Path, default=DIRECTORY / "probabilities.jsonl")
    args = parser.parse_args()
    inputs, rows = matrix()
    if args.live:
        asyncio.run(collect(inputs, OUT / "probabilities.jsonl"))
        return
    snap = read_rows(args.snap)
    old = {p["id"]: p for p in read_rows(ROOT / "candidates/snap.jsonl")}
    result = {
        "snap": summarize(inputs, rows, snap, True),
        "local": summarize(inputs, rows, read_rows(ROOT / "candidates/timer.jsonl"), False),
    }
    result["changed_from_prior"] = sum(
        any(p[k] != old[p["id"]][k] for k in ("choice", "confidence", "contract")) for p in snap
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
