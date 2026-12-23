# Routing benchmark

[All benchmarks](../README.md) · [Cases](cases.json) · [Holdout](holdout.json) · [Runner](../../backend/scripts/routing_benchmark.py) · [Regression tests](../../backend/tests/test_routing_benchmark.py)

[Provider latency comparison, local fine-tuning and Android experiment](../../docs/experiments/ambient-routing.md)

This suite calls the [production routing functions](../../backend/app/services/assistant_ambient.py) directly. It measures routing on synthetic requests without reading a planner, starting a chat agent, executing tools or launching Android.

From `backend/`, use the scripted check to validate decision precedence, allowed choices and grading. It supplies the expected answers, so its score says nothing about model accuracy.

```sh
.venv/bin/python -m scripts.routing_benchmark
.venv/bin/python -m pytest -q tests/test_routing_benchmark.py
```

For a live measurement, set `SUBQ_API_KEY` in the environment or `backend/.env`. Each live trial can make up to two billable SubQ calls per page request and one per Quick Tracking request. No OpenAI key is required.

```sh
.venv/bin/python -m scripts.routing_benchmark --live
.venv/bin/python -m scripts.routing_benchmark --live --dataset holdout
.venv/bin/python -m scripts.routing_benchmark --live --case nav-habits --case work-habits --repeat 3
```

`cases` is the development set used to refine prompts. `holdout` contains paraphrases, other origins and dated destinations that do not repeat development requests. Check both before changing a prompt, and don't tune against the holdout set; add new cases instead.

## Reading the scores

Each run prints the output directory under `artifacts/routing/`. The runner writes one row per trial and request to `cases.jsonl`, then writes `summary.json`. A mismatch in either outcome or path returns exit status 1 after saving the report.

- **Correct** counts matching destination and action. **Exact paths** also require each answer on the expected path to match. A redirect that ends in navigation expects `navigate` and its day (`none` or a relative day). A redirect that needs an agent expects `act`, or a `day` of `other` because navigation cannot open another date or period. A rejected answer can still lead to a correct outcome; speculative calls outside the expected path do not affect either score.
- **Calls** (`by_call`) count every started SubQ request: `stay`, the combined `redirect` request and Quick Tracking's `owner`. **Questions** score each answer within those calls. Ambient page decisions reject timeouts, invalid answers and confidence below 0.8. Live Quick trials without a phone prediction call SubQ and score the final [owner decision](../../docs/quick-tracking.md#quick-routing). A local answer counts as a question and skips the SubQ call. Scripted trials exercise the cloud path with simulated answers. Cancelled calls are reported separately and may still incur charges. `reported_input_tokens` sums the usage SubQ returned for completed calls.
- **Timing** uses wall-clock milliseconds and nearest-rank p50 and p95. Live times include network delays. A row's elapsed time includes overlapping calls; do not sum call times to estimate it.
- **Reproduction** uses a fixed displayed date of 2026-12-15 and empty prior references. The summary records dataset, router and page scope hashes. Keep the dataset fixed when comparing prompts.

## Recorded runs

[2026-12-20 · SubQ Snap 1.3](results/2026-12-20.json) recorded the current router: a separate stay call alongside one request that asks destination, action and day together. Across two trials it matched all 98 development rows and 88 of 90 holdout rows, with a 373 ms median and a p95 of 710 ms on the development set. The only miss stayed on Habits for “How close am I to my weekly writing goal?”. In a back-to-back single trial, the previous concurrent router, which made a separate destination-blind action call, matched 46 of 49 development and 33 of 45 holdout cases. It made 138 calls on the development set against 93 for the current router. Most of its holdout misses turned plain navigation into agent work or dropped a named date.

[2026-12-15 · SubQ Snap 1.3](results/2026-12-15.json) matched all 49 outcomes and decision paths in one trial with the earlier sequential router. We used this same set to refine the prompts, so the score measures the development cases only. The trial included 45 page requests and four Quick Tracking requests, one of which took the direct shortcut. It made 106 provider calls.

## Case format

Each row contains a stable ID, origin, request, expected destination and expected action. For page requests, `act` requires a chat agent and `navigate` ends with navigation. A relative day indicates date-only navigation. Opening Assistant maps to Internal for destination scoring. The current page is never a destination candidate.

Quick Tracking has a separate owner decision. Use the [Q1 owner contract](quick-owner.md) to label requests and distinguish raw predictions from fallback routes. The [dedicated Q1 suite](quick/README.md) has 500 separate examples and a v4 training audit. Its expected actions are `interpret`, `handoff`, `clarify` or `direct` for its explicit navigation shortcut. For full execution and persistence checks, use the [Day suite](../../docs/experiments/assistant-scenarios.md#day-ambient-benchmark).
