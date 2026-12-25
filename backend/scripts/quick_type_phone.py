"""Export one native TS-Ettin prompt to the Android test runner, or compare its log."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from quick_type_native import SNAPSHOT, none_option, state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "prompt",
        choices=[
            "short",
            "tracking",
            "existing",
            "control",
            "direct",
            "direct_other",
            "existing_other",
            "plain_control",
            "plain_direct",
            "plain_direct_other",
        ],
    )
    parser.add_argument("--model", type=Path, help="Export questions from this original model directory.")
    args = parser.parse_args()
    raw = args.snapshot.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SNAPSHOT:
        raise ValueError("Unexpected snapshot")
    paths, cases = json.loads(raw)
    prompt = json.loads((args.output / "prompts.json").read_text())[args.prompt]
    if args.model:
        from dinah import DinahONNX

        model = DinahONNX.from_pretrained(args.model.resolve(), threads=2)
        rows = []
        for query, _, _ in cases:
            ids, positions = model._encode(
                prompt, state(args.prompt, query), paths + [none_option(args.prompt)]
            )
            batch = model._batch([(ids, positions, 1)])
            rows.append([batch["ids"][0].tolist(), positions])
        Path("questions.json").write_text(json.dumps(rows))
        return
    records = [json.loads(line) for line in (args.output / f"{args.prompt}.jsonl").read_text().splitlines()]
    times = []
    matches = correct = 0
    for i, (line, ref, (_, targets, _)) in enumerate(
        zip(Path("choice.log").read_text().splitlines(), records, cases, strict=True)
    ):
        idx, ms, prediction = line.split()
        pred = int(prediction)
        assert i == int(idx) == ref["i"] and 0 <= pred <= len(paths)
        matches += int(ref["choice"] == ("none" if pred == len(paths) else f"type_{pred}"))
        correct += int(pred in (targets or [len(paths)]))
        times.append(float(ms))
    print(args.prompt, "agreement", matches, "correct", correct, "ms", np.percentile(times, [50, 95, 99]))


if __name__ == "__main__":
    main()
