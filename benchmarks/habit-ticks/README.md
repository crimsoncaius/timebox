# Habit-tick benchmark

[All benchmarks](../README.md) · [Fixtures](fixtures.json) · [Cases](cases.json) · [Holdout](holdout.json) · [Runner](../../backend/scripts/habit_tick_benchmark.py) · [Regression tests](../../backend/tests/test_habit_tick_benchmark.py)

This suite evaluates a bounded SubQ Snap fast path ([assistant_habit_decisions.py](../../backend/app/services/assistant_habit_decisions.py)) against the pre-loaded `habits_preread_v1` weeks from [assistant_domain_reads.py](../../backend/app/services/assistant_domain_reads.py), and can compare it side by side with the current Habits specialist agent.

Each case seeds an isolated in-memory SQLite planner from [fixtures.json](fixtures.json) so both the fast path and the Habits specialist see the exact server-generated `habits_preread_v1` payload (including daily, quota, and tracked Checklist Item Habits).

## Offline checks (no paid providers)

From `backend/`:

```sh
uv run --extra dev python -m scripts.habit_tick_benchmark
uv run --extra dev python -m scripts.habit_tick_benchmark --dataset holdout
uv run --extra dev python -m scripts.habit_tick_benchmark --mode agent --case hb-tick-today-basic
uv run --extra dev python -m pytest -q tests/test_habit_tick_benchmark.py
```

Offline scripted runs supply expected answers to verify fixture seeding, choice construction, uniqueness guards, period-state transitions, and scoring without calling any external provider.

## Live runs (billable)

Set `SUBQ_API_KEY` for `--mode fast` (1 SubQ Snap call per case). Set `OPENAI_API_KEY` or `OPENROUTER_API_KEY` as well for `--mode agent` or `--mode compare`.

```sh
uv run --extra dev python -m scripts.habit_tick_benchmark --live --mode fast
uv run --extra dev python -m scripts.habit_tick_benchmark --live --mode fast --dataset holdout
uv run --extra dev python -m scripts.habit_tick_benchmark --live --mode compare --surface habits --case hb-tick-today-basic
```

Tune prompts only against `cases`. Keep `holdout` untouched for final evaluation.

## Reading the scores

Each run writes `cases.jsonl` and `summary.json` under `artifacts/habit-ticks/`.

- **Exact match (`correct`)**: the outcome matches `expected` (`propose` with exact habit/date/action/count, `noop` with exact reason/habit/date/action, `track`, or `fallback`).
- **Confident wrong (`confident_wrong`)**: the fast path committed to a `propose` or `noop` that does not match `expected` (wrong habit, wrong date, wrong action, or proposing on a case that should fall back or track). This is the primary safety metric—especially for quick-access saves with Undo.
- **Safe fallback (`safe_fallback`)**: the fast path abstained (`fallback`) on an eligible `propose` or `noop` case. The full Habits specialist still handles the request.
- **Fast-path coverage (`fast_path_coverage`)**: fraction of eligible `propose`/`noop` cases matched without falling back.
- **Misrouted track (`misrouted_track`)**: quick-access cases where the fast path chose `track` when the case expected `propose`, `noop`, or `fallback`.
- **Timing & tokens**: wall-clock `p50_ms` / `p95_ms` and `reported_input_tokens` (plus `model_calls` in `agent`/`compare` modes).

### Suggested go/no-go bar (held-out set)

- **Confident wrong:** near 0% (target: `0` on `holdout`).
- **Fast-path coverage:** `>= 60%` of eligible single-habit cases.

## Recorded runs

[2026-12-21 · SubQ Snap 1.3 (Step 6 multi-habit)](results/2026-12-21-multi-habit.json) added two-stage per-habit include/exclude selection on the Habits surface (`allow_multi=True`, Quick Access unchanged as single-habit today-only):

- **Development (`cases`, 56 requests):** 55/56 exact match (98.2%), **0 confident wrong**, 33/34 eligible fast-path coverage (97.1% — **5/5 multi-habit/exclusion** including HA1, HA2, filtered visible, explicit pair, and untick pair; 5/5 ambiguous guards), 111,625 input tokens. Single miss (`hb-tick-voice-typo`) safely fell back.
- **Holdout (`holdout`, 46 requests):** 46/46 exact match (100.0%), **0 confident wrong**, 30/30 eligible fast-path coverage (100.0% — **5/5 multi-habit/exclusion** including yesterday-except-reading, subhabit pairs, three named habits, and untick pairs), 92,895 input tokens.

[2026-12-21 · SubQ Snap 1.3 (Step 3 single-habit baseline)](results/2026-12-21.json) recorded the first live baseline with zero prompt tuning between splits:

- **Development (`cases`, 52 requests):** 51/52 exact match (98.1%), **0 confident wrong**, 28/29 eligible fast-path coverage (96.6% — 38/39 Habits, 13/13 Quick Access), p50 408 ms, p95 602 ms, 84,991 input tokens (~1,634/call). Single miss (`hb-tick-voice-typo`, `"Tuck meditation for today"`) safely fell back with intent confidence 0.55.
- **Holdout (`holdout`, 42 requests):** 42/42 exact match (100.0%), **0 confident wrong**, 25/25 eligible fast-path coverage (100.0% — 32/32 Habits, 10/10 Quick Access), p50 389 ms, p95 434 ms, 68,325 input tokens (~1,627/call).

## Tracking-or-ticking assumption (Quick Access)

Quick-access cases tagged `category: "tracking_or_ticking"` currently encode the default rule below until an ADR settles Step 2:

| Example | Expected |
| --- | --- |
| `"Start reading"`, `"Track gym"`, `"Stop tracking"`, `"Switch to reading"` | `track` |
| `"I meditated"`, `"Finished journaling"`, `"Check off water"` | `propose` (tick today) |
| `"I read for 30 minutes"`, `"Did 20 minutes of meditation"` | `track` (timed duration records time, not a silent habit tick) |
| `"Meditation."`, `"Gym."` (bare activity name, HA3) | `fallback` (clarify) |

If Step 2 chooses a different rule for timed durations (e.g. tick as well, or clarify), update only the `tracking_or_ticking` cases and re-score.
