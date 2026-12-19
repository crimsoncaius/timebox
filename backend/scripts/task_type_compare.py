"""Score matched protocol 10 histories offline, using the frozen reviewed rubric."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from scripts.task_type_audit import assess
from scripts.task_type_clarification import responses


def measure(history):
    c = Counter(history["usage"])
    for metric in (
        "questions",
        "answered",
        "unnecessary",
        "repeat_questions",
        "remembered",
        "competing_questions",
        "competing_answers",
        "preference_questions",
        "preference_answers",
    ):
        c[metric] = 0
    seen = set()
    saved = set()
    choices = responses(history["id"])
    for row in history["records"]:
        if "lock" in row:
            saved.discard(row["task"])
            c["lock_errors"] += row["lock"] != row["path"]
            continue
        event = row.get("clarification", {})
        ok = assess(row, False)[1]
        if row["task"] in saved:
            c["preference_opportunities"] += 1
            c["preference_applied"] += bool(event.get("remembered")) and ok
        c["total"] += 1
        c["capture"] += ok
        c["final"] += assess(row, True)[1]
        c["strict_final"] += assess(row, True)[0]
        c["provisional"] += event.get("provisional", False) or event.get("confidence") == "moderate"
        if event.get("asked"):
            c["questions"] += 1
            if event.get("kind") in ("competing", "preference"):
                c[event["kind"] + "_questions"] += 1
                c[event["kind"] + "_answers"] += event["answered"]
            c["unnecessary"] += not event["eligible"]
            c["answered"] += event["answered"]
            c["correct_answers"] += event["answered"] and ok
            if event["answered"] and choices.get(row["task"], (None, False))[1]:
                saved.add(row["task"])
            c["repeat_questions"] += row["task"] in seen
            seen.add(row["task"])
        elif event.get("remembered"):
            c["remembered"] += 1
            c["retained_correct"] += ok
        else:
            c["automatic"] += 1
            c["automatic_correct"] += ok
            c["automatic_assigned"] += row["captured"] is not None
            c["assigned_correct"] += ok and row["captured"] is not None
    return c


def compare(reports):
    totals = defaultdict(lambda: defaultdict(Counter))
    paired = defaultdict(list)
    for h in reports:
        mode = h["architecture"]
        if h["protocol"] != 10:
            raise ValueError("Expected protocol 10")
        paired[h["suite"], h["model"], h["catalog"], h["id"], h["repetition"]].append(mode)
        counts = measure(h)
        suite = h["suite"]
        group = "preferences" if suite == "clarification" else "standard"
        for label in [group, suite + "/suite", group + "/" + h["catalog"]]:
            totals[label][mode].update(counts)
    expected = ["joint", "selective", "split"]
    if any("hybrid" in modes for modes in paired.values()):
        expected.insert(0, "hybrid")
    if any(sorted(modes) != expected for modes in paired.values()):
        raise ValueError("Missing or duplicate architecture in comparison")
    for modes in totals.values():
        for c in modes.values():
            for name, n, d in [
                ("automatic_accuracy", "automatic_correct", "automatic"),
                ("assignment_precision", "assigned_correct", "automatic_assigned"),
                ("capture_accuracy", "capture", "total"),
                ("final_accuracy", "final", "total"),
                ("questions_per_100", "questions", "total"),
                ("answers_per_100", "answered", "total"),
                ("unnecessary_pct", "unnecessary", "questions"),
                ("after_answer_accuracy", "correct_answers", "answered"),
                ("preference_accuracy", "retained_correct", "remembered"),
                ("preference_retention", "preference_applied", "preference_opportunities"),
            ]:
                c[name] = round(100 * c[n] / c[d], 2) if c[d] else None
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    reports = [
        h
        for folder in args.folders
        for h in json.loads((folder / "results.json").read_text(encoding="utf-8"))
    ]
    result = dict(sources=[f.name for f in args.folders], scores=compare(reports))
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
