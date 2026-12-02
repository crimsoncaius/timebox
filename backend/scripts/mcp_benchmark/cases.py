"""Loading benchmark cases and choosing the wording a trial uses."""

from __future__ import annotations

import json

from scripts.mcp_benchmark.clock import BENCHMARK_DIR

SPLITS = ("dev", "heldout")
PROBES = BENCHMARK_DIR / "probes.json"


def load_cases(splits=SPLITS) -> list[dict]:
    return [case for split in splits for case in json.loads((BENCHMARK_DIR / f"{split}.json").read_text())]


def load_probes() -> dict:
    return json.loads(PROBES.read_text())


def wordings(case: dict) -> list[list[str]]:
    return [case["turns"], *case.get("rephrasings", [])]


def wording(case: dict, trial: int) -> list[str]:
    """Trial k uses wording k (the original turns first), so pass^3 spans all three phrasings."""

    options = wordings(case)
    return options[trial % len(options)]
