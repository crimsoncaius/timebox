"""Paired local TypeStrict prompt search and held-out Task Type evaluation."""

import argparse
import hashlib
import json
import random
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from quick_type_native import NONE, SNAPSHOT

FINAL = "be85d87b4e7738443b7bf88f475afb102db6c88457465552edaca0c709cde7b0"
TRAIN = "1e022d72141eea7f658a2a7d7c6d6f52918ee5a070f77e2de05db83490816955"
DIRECT = "Which category best describes what the person is doing?"
ACTION = "Choose the most specific activity being recorded. Focus on the action, ignoring its destination or purpose."
TOPIC = "What kind of activity is this?"
FIELD = "What activity is described in the activity field?"
# instruction, state, criteria, demonstrations, no-match description
OTHER = "Other activity"
BASE = (DIRECT, "name", "path", False, OTHER)
ARMS = {
    "baseline": BASE,
    "control": (None, "name", "path", False, NONE),
    "instructions": (ACTION, "name", "path", False, OTHER),
    "criteria": (DIRECT, "name", "rich", False, OTHER),
    "examples": (DIRECT, "name", "path", True, OTHER),
    "structured": (DIRECT, "context", "path", False, OTHER),
    "combined": (ACTION, "context", "rich", True, OTHER),
    "no_prompt": (None, "name", "path", False, OTHER),
    "topic": (TOPIC, "name", "path", False, OTHER),
    "category": ("Activity category", "name", "path", False, OTHER),
    "focused": (FIELD, "context", "path", False, OTHER),
    "field": (TOPIC, "activity", "path", False, OTHER),
    "compact": (None, "activity", "brief", False, OTHER),
    "rich_unprompted": (None, "name", "rich", False, OTHER),
    "topic_brief": (TOPIC, "name", "brief", False, OTHER),
    "brief_examples": (TOPIC, "name", "brief", True, OTHER),
    "short_none": (None, "name", "path", False, "Unclassified"),
    "topic_none": (TOPIC, "name", "path", False, NONE),
}
REFINE = {
    "description": (DIRECT, "name", "description", False, OTHER),
    "gloss": (DIRECT, "name", "gloss", False, OTHER),
    "gloss_topic": (TOPIC, "name", "gloss", False, OTHER),
    "gloss_no_prompt": (None, "name", "gloss", False, OTHER),
    "topic_rich": (TOPIC, "name", "rich", False, OTHER),
    "gloss_field": (FIELD, "context", "gloss", False, OTHER),
}
PRIMARY = ("baseline", "control", "instructions", "criteria", "examples", "structured", "combined")


def load(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected input {path}")
    return json.loads(data)


def spec(name, training, descriptions=None):
    prompt, field, variant, shots, other = (ARMS | REFINE)[name]
    paths = list(training)[:-1] + [other]
    options = paths.copy()
    if variant == "description":
        options = descriptions.copy()
    elif variant == "gloss":
        options = [f"{path}: {text}" for path, text in zip(paths, descriptions, strict=True)]
    elif variant != "path":
        for i, items in enumerate(training.values()):
            # Fixed examples from the pre-existing support corpus. Never retrieve by test query.
            clues = items[1:4] if variant == "rich" else [items[1]]
            options[i] = paths[i] + " (" + ", ".join(clues) + ")"
    if shots:
        lines = [
            f"{list(training.values())[i][j]} -> {paths[i]}" for i, j in [(7, 2), (35, 3), (13, 0), (43, 2)]
        ]
        prompt = prompt + "\nExamples\n" + "\n".join(lines)
    return prompt, field, options


def state(field, query):
    if field == "context":
        return {"activity": query, "source": "Quick Tracking", "intent": "record time"}
    return {field: query}


def development(rows):
    # One unambiguous phrase per category, plus overlaps, ambiguous phrases and negatives.
    chosen = []
    for i in range(43):
        possible = [j for j, (_, t, *_) in enumerate(rows) if i in t and len(t) == 1]
        if possible:
            chosen.append(possible[0])
    for group, n in (("overlap", 6), ("ambiguous", 9), ("none", 10)):
        chosen.extend([j for j, (_, _, g) in enumerate(rows) if g == group][:n])
    assert len(chosen) == len(set(chosen)) == 64
    return chosen


def init(root):
    from dinah import DinahONNX

    global MODEL
    MODEL = DinahONNX.from_pretrained((root / "ts").resolve(), threads=1)


def evaluate(job):
    prompt, field, options, rows, shuffle = job
    out = []
    for i, query in rows:
        order = list(range(len(options)))
        if shuffle:
            random.Random(113 + i).shuffle(order)
        choices = {str(k): options[k] for k in order}
        a = MODEL.choice(state=state(field, query), criteria=choices, instructions=prompt)
        prob = a["probabilities"]
        if len(prob) != len(options) or not np.isclose(sum(prob.values()), 1):
            raise ValueError("Invalid model response")
        ranks = sorted(prob, key=prob.get, reverse=True)
        assert ranks[0] == a["choice"]
        out.append([i, *map(int, ranks[:3])])
    return out


def score(pred, rows, n):
    hits = neg = wrong_none = top3 = 0
    for i, b, c, d in pred:
        truth = rows[i][1] or [n]
        hits += int(b in truth)
        neg += int(b == n and n in truth)
        wrong_none += int(b == n and n not in truth)
        top3 += int(bool(set(truth).intersection((b, c, d))))
    return dict(total=len(pred), correct=hits, correct_none=neg, false_none=wrong_none, top3=top3)


def suite(pool, folder, training, rows, indices, arms, descriptions=None):
    folder.mkdir()
    futures = {}
    for name in arms:
        params = spec(name.removesuffix("_shuffle"), training, descriptions)
        tasks = []
        for start in range(0, len(indices), 8):
            part = [(i, rows[i][0]) for i in indices[start : start + 8]]
            tasks.append(pool.submit(evaluate, (*params, part, name.endswith("_shuffle"))))
        futures[name] = tasks
    results = {}
    for name, tasks in futures.items():
        pred = [item for task in tasks for item in task.result()]
        assert [v[0] for v in pred] == indices
        (folder / f"{name}.json").write_text(json.dumps(pred))
        results[name] = score(pred, rows, len(training) - 1)
        print(folder.name, name, results[name], flush=True)
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--workers", type=int, default=7)
    group = cli.add_mutually_exclusive_group()
    group.add_argument(
        "--controls",
        action="store_true",
        help="Additional fixed no-instruction and short-question comparisons.",
    )
    group.add_argument("--refine", action="store_true", help="Separate search using written descriptions.")
    group.add_argument(
        "--remaining",
        type=Path,
        help="Run the locked primary winner on the other 236 original cases. Supply the primary study output directory.",
    )
    args = cli.parse_args()
    root = args.root
    paths, dev = load(root / "frozen.json", SNAPSHOT)
    training = load(root / "lab/training.json", TRAIN)
    assert list(training) == paths + ["unspecified"]
    variants = REFINE if args.refine else ARMS
    descriptions = None
    if args.refine:
        raw = (root / "lab/criteria.txt").read_bytes()
        if (
            hashlib.sha256(raw).hexdigest()
            != "44352518d79fab1511882610f018cd2252cfa9e36f3f563ea534a750bffd4db1"
        ):
            raise ValueError("Unexpected descriptions")
        descriptions = raw.decode().splitlines()
        assert len(descriptions) == len(training)
    args.out.mkdir()
    with ProcessPoolExecutor(args.workers, initializer=init, initargs=(root,)) as pool:
        if args.remaining:
            chosen = json.loads((args.remaining / "selection.json").read_text())["winner"]
            seen = set(development(dev))
            indices = [i for i in range(len(dev)) if i not in seen]
            results = suite(pool, args.out / "test", training, dev, indices, [chosen])
            (args.out / "scores.json").write_text(json.dumps(results, indent=2))
            return
        if args.controls:
            catalog, test = load(root / "lab/final.json", FINAL)
            assert catalog == paths
            results = suite(
                pool, args.out / "test", training, test, list(range(len(test))), ["no_prompt", "topic"]
            )
            (args.out / "scores.json").write_text(json.dumps(results, indent=2))
            return
        search = suite(pool, args.out / "dev", training, dev, development(dev), variants, descriptions)
        winner = max(
            search, key=lambda a: (search[a]["correct"], search[a]["top3"], search[a]["correct_none"])
        )
        print("Locked winner", winner, flush=True)
        (args.out / "selection.json").write_text(
            json.dumps(dict(winner=winner, arms=variants, search=search), indent=2)
        )
        catalog, test = load(root / "lab/final.json", FINAL)
        assert catalog == paths
        fixed = ("gloss",) if args.refine else PRIMARY
        arms = list(dict.fromkeys([*fixed, winner, winner + "_shuffle"]))
        result = suite(pool, args.out / "test", training, test, list(range(len(test))), arms, descriptions)
        (args.out / "scores.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
