# Routing benchmark

[All benchmarks](../README.md) · [Cases](cases.json) · [Runner](../../backend/scripts/routing_benchmark.py) · [Regression tests](../../backend/tests/test_routing_benchmark.py)

[Provider latency comparison, local fine-tuning and Android experiment](../../docs/experiments/ambient-routing.md)

This suite calls the [production routing functions](../../backend/app/services/assistant_ambient.py) directly. It measures routing on synthetic requests without reading a planner, starting a chat agent, executing tools or launching Android.

From `backend/`, use the scripted check to validate decision precedence, allowed choices and grading. It supplies the expected answers, so its score says nothing about model accuracy.

```sh
.venv/bin/python -m scripts.routing_benchmark
.venv/bin/python -m pytest -q tests/test_routing_benchmark.py
```

For a live measurement, set `SUBQ_API_KEY` in the environment or `backend/.env`. Each live trial can make up to three billable SubQ calls per page request and one per Quick Tracking request. No OpenAI key is required.

```sh
.venv/bin/python -m scripts.routing_benchmark --live
.venv/bin/python -m scripts.routing_benchmark --live --case nav-habits --case work-habits --repeat 3
```

## Reading the scores

Each run prints the output directory under `artifacts/routing/`. The runner writes one row per trial and request to `cases.jsonl`, then writes `summary.json`. A mismatch in either outcome or path returns exit status 1 after saving the report.

- **Correct** counts matching destination and action. **Exact paths** also require each decision on the expected path to match. A rejected decision can still lead to a correct outcome; speculative calls outside the expected path do not affect either score.
- **Stage counts** include every started call, including speculative calls. Rejected calls include timeouts, invalid answers and confidence below 0.8. Cancelled calls are reported separately and may still incur charges.
- **Timing** uses wall-clock milliseconds and nearest-rank p50 and p95. Live times include network delays. A row's elapsed time includes overlapping decisions; do not sum stage times to estimate it.
- **Reproduction** uses a fixed displayed date of 2026-12-15 and empty prior references. The summary records dataset, router and page scope hashes. Keep the dataset fixed when comparing prompts.

## Recorded runs

[2026-12-15 · SubQ Snap 1.3](results/2026-12-15.json) matched all 49 outcomes and decision paths in one trial with the earlier sequential router. We used this same set to refine the prompts, so the score measures the development cases only. The trial included 45 page requests and four Quick Tracking requests, one of which took the direct shortcut. It made 106 provider calls.

## Case format

Each row contains a stable ID, origin, request, expected destination and expected action. For page requests, `act` requires a chat agent and `navigate` ends with navigation. A relative day indicates date-only navigation. Opening Assistant maps to Internal for destination scoring. The current page is never a candidate in the second decision.

Quick Tracking has a separate owner decision. Its expected actions are `interpret`, `handoff`, `clarify` or `direct` for its explicit navigation shortcut. For full execution and persistence checks, use the [Day suite](../../docs/experiments/assistant-scenarios.md#day-ambient-benchmark).
