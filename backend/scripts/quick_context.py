"""Export or score paired, synthetic Quick owner inputs. No network or planner access."""

import argparse
import csv
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path
from statistics import mean
from time import perf_counter_ns

from app.ai.decisions import usable
from app.services.quick_tracking_selection import words
from scripts.quick_owner_benchmark import OWNERS, ROOT, case_id, read_rows, score

# Scenario, active timer, Habit, Task, provisional target for ambiguous completions.
SCENARIOS = [
    ("timer", "match", None, None, "continue"),
    ("habit", None, "open", None, "habits"),
    ("task", None, None, "open", "battle_plan"),
    ("completed", None, "done", None, "habits"),
    ("timer_habit", "match", "open", None, "clarify"),
    ("habit_task", None, "open", "open", "clarify"),
    ("other_timer", "other", "done", "open", "battle_plan"),
    ("empty", None, None, None, "clarify"),
]
ARMS = "MAHT"


def families(split):
    with (ROOT / "context.csv").open() as file:
        return [f for f in csv.DictReader(file) if f["split"] == split]


def retrieve(message, candidates, complete=True):
    if not complete:
        return None, False
    query = set(words(message).split())
    matches = [r for r in candidates if set(words(r["label"]).split()) <= query]
    return matches[:3], len(matches) > 3


def snapshot(f, scenario, mode, stats):
    _, timer, habit, task, _ = scenario
    label = f["label"]
    active = {"label": label if timer == "match" else "Cooking"} if timer else None
    result = {"current_activity": active}
    for key, status, field in (("habits", habit, "completed_today"), ("tasks", task, "completed")):
        expected = [{"label": label, field: status == "done"}] if status else []
        if mode == "oracle":
            result[key] = expected
            continue
        candidates = [
            {"label": name, field: False} for name in ("Kitchen cleanup", "Laundry list", "Tax filing")
        ]
        # A second record with a shorter, overlapping name.
        if label == "Cello practice":
            candidates.append({"label": "Practice", field: False})
        candidates.extend(expected)
        start = perf_counter_ns()
        found, truncated = retrieve(f["message"], candidates)
        stats["lookup_ns"] += perf_counter_ns() - start
        stats["lookups"] += 1
        stats["truncated"] += truncated
        stats["target"] += len(expected)
        stats["returned"] += len(found)
        stats["hits"] += sum(r in expected for r in found)
        result[key] = found
    return result


def build(split, mode):
    inputs, rows, stats = {}, [], Counter()
    for f in families(split):
        for scenario in SCENARIOS:
            context = snapshot(f, scenario, mode, stats)
            state = {"message": f["message"], "origin": {"page": "quick"}, "references": {}}
            for arm, key in zip(ARMS, (None, "current_activity", "habits", "tasks"), strict=True):
                if key and key in context:
                    state[key] = context[key]
                start = perf_counter_ns()
                data = json.dumps(state, sort_keys=True, ensure_ascii=False).encode()
                stats["serialization_ns"] += perf_counter_ns() - start
                stats[f"bytes_{arm}"] += len(data)
                uid = hashlib.sha256(data).hexdigest()[:16]
                inputs[uid] = state.copy()
                rows.append(
                    dict(
                        family=f["family"],
                        scenario=scenario[0],
                        arm=arm,
                        uid=uid,
                        explicit=bool(f["explicit"]),
                        owner=f["explicit"] or scenario[-1],
                    )
                )
    if mode == "retrieval":
        stats["precision"] = stats["hits"] / stats["returned"] if stats["returned"] else None
        stats["recall"] = stats["hits"] / stats["target"]
    stats.update(unique=len(inputs), logical=len(rows))
    return inputs, rows, stats


def compare(rows, left, right, field):
    before = [r for r in rows if r["arm"] == left]
    after = [r for r in rows if r["arm"] == right]
    counts = Counter()
    by_family = Counter()
    sizes = Counter()
    for a, b in zip(before, after, strict=True):
        assert (a["family"], a["scenario"]) == (b["family"], b["scenario"])
        change = int(b[field]) - int(a[field])
        counts.update(
            corrected=change > 0, newly_wrong=change < 0, lost_explicit=b["explicit"] and change < 0
        )
        by_family[b["family"]] += change
        sizes[b["family"]] += 1
    effects = [value / sizes[k] for k, value in by_family.items()]
    rng = random.Random(42)
    samples = sorted(mean(rng.choices(effects, k=len(effects))) for _ in range(1000))
    return dict(counts, delta=mean(effects), family_bootstrap_95=[samples[24], samples[974]])


def grade(inputs, rows, predictions):
    indexed = {p["id"]: p for p in predictions}
    if len(indexed) != len(predictions) or indexed.keys() != inputs.keys():
        raise ValueError("Expected one prediction for each unique visible state")
    # Reuse baseline grading on logical rows, including repeated states with different targets.
    results = {}
    for arm in ARMS:
        cases, expanded = [], []
        groups = {}
        for r in rows:
            if r["arm"] != arm:
                continue
            p = indexed[r["uid"]]
            answer = usable({"type": "choice", **p}, dict.fromkeys(OWNERS, ""))
            raw = answer.choice if answer else "invalid"
            effective = raw if answer and answer.confidence >= 0.8 else "continue"
            r.update(raw=raw == r["owner"], effective=effective == r["owner"])
            for group in (r["scenario"], "explicit" if r["explicit"] else "ambiguous"):
                groups.setdefault(group, Counter()).update(
                    count=1, raw=r["raw"], effective=r["effective"], routed_clarify=effective == "clarify"
                )
            case = dict(message=r["family"] + "/" + r["scenario"], owner=r["owner"])
            cases.append(case)
            expanded.append(dict(p, id=case_id(case)))
        results[arm] = dict(score(cases, expanded), groups=groups)
    results["paired"] = {
        pair: {field: compare(rows, *pair, field) for field in ("raw", "effective")}
        for pair in ("MA", "AH", "HT", "MT")
    }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "holdout"), default="development")
    parser.add_argument("--mode", choices=("oracle", "retrieval"), default="oracle")
    parser.add_argument("--predictions", type=Path)
    args = parser.parse_args()
    inputs, rows, stats = build(args.split, args.mode)
    if args.predictions:
        print(
            json.dumps(dict(stats=stats, results=grade(inputs, rows, read_rows(args.predictions))), indent=2)
        )
    else:
        print(json.dumps(stats), file=sys.stderr)
        for uid in sorted(inputs):
            print(json.dumps(dict(id=uid, state=inputs[uid])))


if __name__ == "__main__":
    main()
