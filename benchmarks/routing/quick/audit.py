"""Offline audit of the original S23 v4 training artifact and legacy evaluation inputs."""

import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from app.services.assistant_ambient import quick_navigation

HERE = Path(__file__).resolve().parent
V4 = "bdb8dface5bed7ccd1ea5abd7e25c2d76446158293d84bee477ec94a45df18a0"


def normalize(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def audit(root):
    data = (root / "artifacts/routing-v4/train.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != V4:
        raise ValueError("Expected the original December 22 v4 train.json")
    rows = json.loads(data)
    prior = {normalize(text) for text, _, _ in rows}
    splits = [set(), set()]
    for validation in (False, True):
        labels = defaultdict(set)
        counts = Counter()
        shortcuts = Counter()
        for text, heads, flag in rows:
            if flag != validation:
                continue
            splits[flag].add(normalize(text))
            if "owner" not in heads:
                continue
            owner = heads["owner"]
            if quick_navigation(text):
                shortcuts[heads["action"]] += 1
            labels[normalize(text)].add(owner)
            counts[owner, heads["action"]] += 1
        print("validation" if validation else "training", counts.total(), counts)
        print("Shortcut bypass", shortcuts)
        print("unique messages", len(labels), "conflicting owners", sum(len(v) > 1 for v in labels.values()))
    print("Shared normalized train/validation inputs", len(splits[0] & splits[1]))
    for owner in ("continue", "habits"):
        texts = [
            re.sub(r"^(Hey, |Please |Can you |Could you |I need you to )", "", t)
            for t, h, v in rows
            if not v and h.get("owner") == owner
        ]
        # Conservative flags for known generator templates. Review before relabeling.
        pattern = (
            r"^(Leave room|Split the|Fix my actual|Move the|When does|What |Put |Extend |Reserve |Plan |Add |Reschedule )"
            if owner == "continue"
            else r"^Edit my .* routine$"
        )
        print(owner, "review candidates", Counter(t.split()[0] for t in texts if re.match(pattern, t)))
    assets = root / "android/app/src/shadowRouterTest/assets"
    for name in ("contrast", "diverse"):
        prior.update(normalize(row[1]) for row in json.loads((assets / f"{name}.json").read_text()))
    raw = root / "benchmarks/results/2026-12-22-s23/raw-seven/cases.jsonl"
    for line in raw.read_text().splitlines():
        prior.update(map(normalize, json.loads(line)["inputs"]))
    for name in ("cases", "holdout"):
        prior.update(normalize(row[2]) for row in json.loads((HERE.parent / f"{name}.json").read_text()))
    development = []
    for name in ("development", "holdout"):
        current = [json.loads(line)["message"] for line in (HERE / f"{name}.jsonl").read_text().splitlines()]
        overlaps = [text for text in current if normalize(text) in prior]
        print(name, "overlaps", overlaps)
        if overlaps:
            raise SystemExit(1)
        tokens = [set(normalize(text).split()) for text in current]
        near = sum(len(a & b) / len(a | b) >= 0.55 for a in development for b in tokens)
        if development:
            print("Cross-split word-set Jaccard >= 0.55", near)
        development = tokens
        prior.update(map(normalize, current))

    with (HERE / "context.csv").open() as file:
        for row in csv.DictReader(file):
            key = normalize(row["message"])
            if key in prior or quick_navigation(row["message"]):
                raise ValueError(row["family"])
            prior.add(key)
    print("Context families passed overlap and shortcut checks")


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
