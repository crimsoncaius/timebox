"""Replay matched full-context results from assistant_decisions without additional API calls."""

import argparse
import json
from statistics import median, quantiles


def load(path, model):
    rows = {}
    with open(path, encoding="utf-8") as results:
        for line in results:
            row = json.loads(line)
            if row["mode"] != "full":
                continue
            key = row["case"], row["trial"]
            if key in rows or row["model"] != model:
                raise ValueError(f"Unexpected model or duplicate trial in {path}")
            rows[key] = row
    return rows


def direct_to_terra(state):
    screen = state.get("invocation", {})
    if screen.get("page") == "Habits" and len(screen["visible"]) > 1:
        return True
    records = state["records"]
    if isinstance(records, dict) and "visible_after_capture" in records:
        return screen.get("visible_ids") != records["visible_after_capture"]
    return False


def replay(snap, terra, guarded):
    timings = []
    misses = []
    direct = escalated = 0
    for key, first in snap.items():
        second = terra[key]
        if any(first[k] != second[k] for k in ["state", "expected", "options"]) or list(
            first["options"]
        ) != list(second["options"]):
            raise ValueError(f"Mismatched input for {key}")
        selected = first
        seconds = first["seconds"]
        if guarded and direct_to_terra(first["state"]):
            direct += 1
            selected = second
            seconds = second["seconds"]
        elif first["choice"] == "ask" or first["confidence"] < 0.8:
            escalated += 1
            selected = second
            seconds += second["seconds"]
        timings.append(seconds)
        if selected["choice"] not in first["expected"]:
            misses.append(key)
    return dict(
        guarded=guarded,
        trials=len(timings),
        misses=misses,
        direct_terra=direct,
        escalated=escalated,
        median_seconds=median(timings),
        p90_seconds=quantiles(timings, n=10, method="inclusive")[8],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snap")
    parser.add_argument("terra")
    args = parser.parse_args()
    snap = load(args.snap, "subq-snap-1.3")
    terra = load(args.terra, "gpt-6.1-terra")
    if len(snap) < 2 or snap.keys() != terra.keys():
        parser.error("Provide matching Snap and Terra runs with at least two full-context trials")
    for guarded in [False, True]:
        print(json.dumps(replay(snap, terra, guarded)))
