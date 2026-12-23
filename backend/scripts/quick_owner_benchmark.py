"""Export message-only Q1 inputs or grade saved predictions. Never calls a provider."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from app.ai.decisions import usable
from app.services.assistant_ambient import SPECIALISTS

ROOT = Path(__file__).resolve().parents[2] / "benchmarks/routing/quick"
OWNERS = SPECIALISTS | {"continue", "internal", "clarify"}


def read_rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def case_id(row):
    # Never leak the family or expected owner to a predictor.
    return hashlib.sha256(row["message"].encode()).hexdigest()[:16]


def score(cases, predictions):
    by_id = {p["id"]: p for p in predictions}
    if len(by_id) != len(predictions) or set(by_id) != {case_id(c) for c in cases}:
        raise ValueError("Supply exactly one prediction per exported ID. Use null for an abstention.")
    totals = Counter()
    confusions = {owner: Counter() for owner in sorted(OWNERS)}
    for case in cases:
        expected = case["owner"]
        allowed = {expected, *case.get("acceptable", [])}
        answer = usable({"type": "choice", **by_id[case_id(case)]}, dict.fromkeys(OWNERS, ""))
        choice = answer.choice if answer else "invalid"
        confusions[expected][choice] += 1
        accepted = answer is not None and answer.confidence >= 0.8
        effective = choice if accepted else "continue"
        totals.update(
            count=1,
            preferred=choice == expected,
            raw=choice in allowed,
            accepted=accepted,
            confident_errors=accepted and choice not in allowed,
            fallback_matches=not accepted and effective in allowed,
            effective=effective in allowed,
        )
    n, accepted = totals["count"], totals["accepted"]
    return dict(
        totals,
        raw_accuracy=totals["raw"] / n,
        preferred_accuracy=totals["preferred"] / n,
        coverage=accepted / n,
        abstentions=n - accepted,
        accepted_accuracy=(accepted - totals["confident_errors"]) / accepted if accepted else None,
        effective_accuracy=totals["effective"] / n,
        raw_confusion=confusions,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "holdout"), default="development")
    parser.add_argument("--predictions", type=Path)
    args = parser.parse_args()
    cases = read_rows(ROOT / f"{args.split}.jsonl")
    if args.predictions:
        print(json.dumps(score(cases, read_rows(args.predictions)), indent=2))
    else:
        for case in sorted(cases, key=case_id):
            print(json.dumps({"id": case_id(case), "message": case["message"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
