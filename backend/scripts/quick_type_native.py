"""Replay the private Quick Tracking snapshot with the original TS-Ettin choice head."""

import argparse
import hashlib
import json
import random
from pathlib import Path
from time import perf_counter

import numpy as np

PROMPTS = Path(__file__).resolve().parents[2] / "benchmarks/task-types/native-prompts.json"
SNAPSHOT = "81b961f5c53d319fcbbe3eb4dd4a5eaf661203531d50b3872c0470ebe7edd39a"
NONE = "None of these Task Types suitably classifies the entered name."


def none_option(name):
    return "Other activity" if name.removesuffix("_shuffled").endswith("_other") else NONE


def state(name, query):
    return query if name.startswith("plain_") else {"name": query}


def run(model, paths, cases, name, prompt, output):
    choices = [(f"type_{i}", path) for i, path in enumerate(paths)] + [("none", none_option(name))]
    model.choice(state=state(name, "Warmup"), criteria=dict(choices), instructions=prompt)
    rng = random.Random(20261223)
    with (output / f"{name}.jsonl").open("x") as out:
        for i, (query, _, _) in enumerate(cases):
            if name.endswith("shuffled"):
                rng.shuffle(choices)
            criteria = dict(choices)
            start = perf_counter()
            answer = model.choice(state=state(name, query), criteria=criteria, instructions=prompt)
            elapsed = (perf_counter() - start) * 1000
            if set(answer["probabilities"]) != criteria.keys() or answer["choice"] not in criteria:
                raise ValueError("Missing or unknown choice")
            print(json.dumps(dict(i=i, ms=elapsed, **answer)), file=out)


def grade(path, cases):
    records = [json.loads(line) for line in path.read_text().splitlines()]
    hits = dict(single=0, overlap=0, ambiguous=0, none=0)
    top3 = false_none = assigned = correct_assigned = 0
    decisions = []
    for i, ((_, targets, group), r) in enumerate(zip(cases, records, strict=True)):
        assert i == r["i"]
        valid = {f"type_{t}" for t in targets} or {"none"}
        pred = r["choice"]
        decisions.append(pred)
        hits[group] += int(pred in valid)
        ranks = sorted(r["probabilities"], key=r["probabilities"].get, reverse=True)
        if targets:
            top3 += int(bool(set(ranks[:3]) & valid))
            false_none += int(pred == "none")
        if pred != "none":
            assigned += 1
            correct_assigned += int(pred in valid)
    print(
        path.stem,
        hits,
        "total",
        sum(hits.values()),
        "top3",
        top3,
        "false_none",
        false_none,
        "correct/assigned",
        correct_assigned,
        assigned,
        "ms",
        np.percentile([r["ms"] for r in records], [50, 95]).round(2),
        flush=True,
    )
    return decisions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", type=Path, help="Local upstream model. Omit to regrade.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--order",
        action="store_true",
        help="Check option order on the best fixed-order control and prompted runs.",
    )
    mode.add_argument("--plain", action="store_true", help="Pass the raw utterance as state.")
    mode.add_argument(
        "--followup", action="store_true", help="Test the alternate no-match description and direct question."
    )
    args = parser.parse_args()
    raw = args.snapshot.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SNAPSHOT:
        raise ValueError("Unexpected snapshot")
    paths, cases = json.loads(raw)
    prompts = json.loads(PROMPTS.read_text())
    prompts["shuffled"] = prompts["tracking"]
    direct = prompts.pop("direct")
    if args.plain:
        prompts = {
            "plain_control": None,
            "plain_direct": direct,
            "plain_direct_other": direct,
            "plain_direct_shuffled": direct,
        }
    if args.followup:
        prompts = {
            "direct": direct,
            "direct_other": direct,
            "existing_other": prompts["existing"],
            "direct_shuffled": direct,
        }
    if args.order:
        prompts = {"control_shuffled": None, "direct_other_shuffled": direct}
    if args.model:
        from dinah import DinahONNX

        model = DinahONNX.from_pretrained(args.model.resolve(), threads=2)
        args.output.mkdir(parents=True, exist_ok=False)
        (args.output / "prompts.json").write_text(json.dumps(prompts, indent=2))
    elif json.loads((args.output / "prompts.json").read_text()) != prompts:
        raise ValueError("Saved prompt set differs from this replay")
    results = {}
    for name, prompt in prompts.items():
        if args.model:
            run(model, paths, cases, name, prompt, args.output)
        results[name] = grade(args.output / f"{name}.jsonl", cases)
    if args.order:
        for folder, name in [("native", "control"), ("followup", "direct_other")]:
            original = grade(args.output.parent / folder / f"{name}.jsonl", cases)
            print(
                name,
                "order changes",
                sum(a != b for a, b in zip(original, results[name + "_shuffled"], strict=True)),
            )
        return
    first, second = ("direct", "direct_shuffled") if args.followup else ("tracking", "shuffled")
    if args.plain:
        first, second = "plain_direct", "plain_direct_shuffled"
    print("Order changes", sum(a != b for a, b in zip(results[first], results[second], strict=True)))


if __name__ == "__main__":
    main()
