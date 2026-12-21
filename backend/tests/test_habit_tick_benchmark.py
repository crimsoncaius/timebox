import asyncio

import pytest

from app.ai import decisions
from app.core.config import get_settings
from app.services import assistant_habit_decisions as habit_decisions
from scripts import habit_tick_benchmark as bench


def _answers(payload, values, confidence=1.0):
    return {
        "answers": {
            q: {"type": "choice", "confidence": confidence, "choice": values[q]}
            for q in payload["questions"]
        }
    }


@pytest.mark.parametrize("dataset", bench.DATASETS)
def test_scripted_datasets_cover_both_surfaces_and_never_call_a_provider(monkeypatch, dataset):
    async def offline(*args):
        pytest.fail("Unexpected provider request")

    cases = bench.load_cases(dataset)
    fixtures = bench.load_fixtures()
    prereads = bench.materialize_prereads(cases, fixtures)

    monkeypatch.setattr(decisions, "send", offline)
    monkeypatch.setattr(get_settings(), "subq_api_key", "scripted")

    rows = []
    for case in cases:
        screen = case.get("screen") or {}
        displayed = screen.get("date") if screen.get("page") in habit_decisions.DATED_PAGES else None
        rows.append(asyncio.run(bench.evaluate_fast(case, prereads[(case["fixture"], displayed)], live=False)))

    assert len({r["case"] for r in rows}) == len(rows)
    summary = bench.summarize_fast(rows)
    assert not summary["failures"], summary["failures"]
    assert summary["confident_wrong"] == 0
    assert set(summary["by_surface"]) == {"habits", "quick"}
    assert "tracking_or_ticking" in summary["by_category"]
    assert "checklist_item" in summary["by_category"]


def test_holdout_does_not_repeat_development_requests():
    dev = bench.load_cases("cases")
    holdout = bench.load_cases("holdout")
    dev_msgs = {c["message"].strip().rstrip(".!?").casefold() for c in dev}
    holdout_msgs = {c["message"].strip().rstrip(".!?").casefold() for c in holdout}
    assert not (dev_msgs & holdout_msgs)


def test_duplicate_and_colliding_names_are_rejected_even_at_full_confidence(monkeypatch):
    fixtures = bench.load_fixtures()
    cases = [c for c in bench.load_cases("cases") if c["fixture"] == "duplicate"]
    prereads = bench.materialize_prereads(cases, fixtures)
    bundle = prereads[("duplicate", "2026-12-12")]
    weeks = bundle["weeks"]
    ref_to_key = bundle["ref_to_key"]
    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")

    async def pick(habit_ref):
        async def request(payload, timeout):
            return _answers(
                payload,
                {"intent": "tick", "habit": f"h_{ref_to_key[habit_ref]}", "day": "2026-12-12", "count": "one"},
                confidence=1.0,
            )

        monkeypatch.setattr(decisions, "send", request)

    # Exact duplicate parent habit ("Reading" daily vs "Reading" quota) must always fall back.
    asyncio.run(pick("reading_daily"))
    dup = asyncio.run(habit_decisions.decide_habit_tick("Tick reading today", weeks, {"page": "habits", "date": "2026-12-12"}))
    assert dup.status == "fallback" and dup.reason == "ambiguous_habit_name"

    # Colliding subhabit ("Stretch" under Morning & Evening routine) without parent name must fall back.
    asyncio.run(pick("morning_routine:stretch"))
    colliding = asyncio.run(habit_decisions.decide_habit_tick("Tick stretch today", weeks, {"page": "habits", "date": "2026-12-12"}))
    assert colliding.status == "fallback" and colliding.reason == "ambiguous_habit_name"

    # Naming the parent disambiguates the subhabit and allows the fast path.
    disambiguated = asyncio.run(
        habit_decisions.decide_habit_tick("Tick morning routine stretch today", weeks, {"page": "habits", "date": "2026-12-12"})
    )
    assert disambiguated.status == "propose" and disambiguated.habit_key == ref_to_key["morning_routine:stretch"]


@pytest.mark.parametrize("weak_question", ["intent", "habit", "day", "count"])
def test_low_confidence_on_any_question_falls_back_safely(monkeypatch, weak_question):
    fixtures = bench.load_fixtures()
    case = next(c for c in bench.load_cases("cases") if c["id"] == "hb-tick-today-basic")
    bundle = bench.materialize_prereads([case], fixtures)[("standard", "2026-12-12")]
    med_key = bundle["ref_to_key"]["meditation"]

    async def request(payload, timeout):
        data = _answers(payload, {"intent": "tick", "habit": f"h_{med_key}", "day": "2026-12-12", "count": "one"}, 0.95)
        data["answers"][weak_question]["confidence"] = 0.79
        return data

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", request)
    row = asyncio.run(bench.evaluate_fast(case, bundle, live=True))
    assert row["actual"] == {"status": "fallback"}
    assert row["safe_fallback"] is True
    assert row["confident_wrong"] is False


def test_quick_surface_rejects_backdated_ticks_and_grader_catches_confident_wrong(monkeypatch):
    fixtures = bench.load_fixtures()
    backdated = next(c for c in bench.load_cases("cases") if c["id"] == "qk-fallback-backdated-quick")
    track_case = next(c for c in bench.load_cases("cases") if c["id"] == "qk-track-start-reading")
    bundle = bench.materialize_prereads([backdated, track_case], fixtures)[("standard", None)]
    med_key = bundle["ref_to_key"]["meditation"]

    async def pick_yesterday(payload, timeout):
        return _answers(payload, {"intent": "tick", "habit": f"h_{med_key}", "day": "2026-12-11", "count": "one"}, 0.99)

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", pick_yesterday)
    row = asyncio.run(bench.evaluate_fast(backdated, bundle, live=True))
    assert row["actual"] == {"status": "fallback"} and row["reason"] == "quick_non_today"
    assert row["correct"] is True and row["confident_wrong"] is False

    # Confidently proposing a tick on a tracking request must be flagged as confident_wrong.
    async def wrong_tick(payload, timeout):
        return {
            **_answers(payload, {"intent": "tick", "habit": f"h_{med_key}", "day": "2026-12-12", "count": "one"}, 0.92),
            "usage": {"input_tokens": 120},
        }

    monkeypatch.setattr(decisions, "send", wrong_tick)
    bad = asyncio.run(bench.evaluate_fast(track_case, bundle, live=True))
    assert bad["correct"] is False
    assert bad["confident_wrong"] is True
    summary = bench.summarize_fast([row, bad])
    assert summary["confident_wrong"] == 1
    assert summary["confident_wrong_cases"] == ["qk-track-start-reading"]
    assert summary["reported_input_tokens"] == 120


def test_agent_mode_scripted_proposes_from_preread_without_read_habits():
    fixtures = bench.load_fixtures()
    cases = bench.load_cases("cases")
    selected = [
        next(c for c in cases if c["id"] == "hb-tick-today-basic"),
        next(c for c in cases if c["id"] == "hb-tick-ha8-checklist-item"),
        next(c for c in cases if c["id"] == "hb-fallback-lookalike-question"),
    ]
    rows = [asyncio.run(bench.evaluate_agent(case, fixtures, live=False)) for case in selected]
    summary = bench.summarize_agent(rows)
    assert not summary["failures"]
    assert summary["total_read_habits_calls"] == 0
    assert [r["model_calls"] for r in rows] == [2, 2, 1]


def test_multi_habit_requires_confident_per_habit_answers_and_guards_duplicates(monkeypatch):
    fixtures = bench.load_fixtures()
    ha1 = next(c for c in bench.load_cases("cases") if c["id"] == "hb-fallback-ha1-exclusion")
    dup_multi = next(c for c in bench.load_cases("cases") if c["id"] == "hb-fallback-multi-ambiguous-dup")
    prereads = bench.materialize_prereads([ha1, dup_multi], fixtures)
    bundle = prereads[("standard", "2026-12-12")]
    ref = bundle["ref_to_key"]
    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")

    # 1. HA1 succeeds in 2 calls when every per-habit decision clears threshold.
    calls = []

    async def ha1_snap(payload, timeout):
        questions = payload["questions"]
        calls.append(set(questions))
        if "intent" in questions:
            return _answers(payload, {"intent": "tick", "habit": "multiple", "day": "2026-12-12", "count": "one"}, 0.95)
        include = {f"inc_{ref['exercise']}", f"inc_{ref['journaling']}"}
        return _answers(payload, {q: "include" if q in include else "exclude" for q in questions}, 0.95)

    monkeypatch.setattr(decisions, "send", ha1_snap)
    row = asyncio.run(bench.evaluate_fast(ha1, bundle, live=True))
    assert row["correct"] is True and row["confident_wrong"] is False
    assert row["calls"] == 2
    assert row["actual"] == {
        "status": "propose_many", "habits": ["exercise", "journaling"],
        "date": "2026-12-12", "action": "tick", "count": 1,
    }
    # Already-met Reading was filtered out before Call 2.
    assert f"inc_{ref['reading']}" not in calls[1]

    # 2. If even ONE habit in Call 2 has confidence < 0.8, the whole batch falls back safely.
    async def uncertain_one(payload, timeout):
        questions = payload["questions"]
        if "intent" in questions:
            return _answers(payload, {"intent": "tick", "habit": "multiple", "day": "2026-12-12", "count": "one"}, 0.95)
        data = _answers(payload, {q: "exclude" for q in questions}, 0.95)
        data["answers"][f"inc_{ref['meditation']}"]["confidence"] = 0.72
        return data

    monkeypatch.setattr(decisions, "send", uncertain_one)
    uncertain = asyncio.run(bench.evaluate_fast(ha1, bundle, live=True))
    assert uncertain["actual"] == {"status": "fallback"}
    assert uncertain["safe_fallback"] is True and uncertain["confident_wrong"] is False

    # 3. Wrongly including Meditation on HA1 is graded as confident_wrong.
    async def wrong_exclusion(payload, timeout):
        questions = payload["questions"]
        if "intent" in questions:
            return _answers(payload, {"intent": "tick", "habit": "multiple", "day": "2026-12-12", "count": "one"}, 0.95)
        include = {f"inc_{ref['meditation']}", f"inc_{ref['exercise']}", f"inc_{ref['journaling']}"}
        return _answers(payload, {q: "include" if q in include else "exclude" for q in questions}, 0.95)

    monkeypatch.setattr(decisions, "send", wrong_exclusion)
    bad = asyncio.run(bench.evaluate_fast(ha1, bundle, live=True))
    assert bad["correct"] is False and bad["confident_wrong"] is True

    # 4. Duplicate habit name inside a multi-habit selection falls back even at 1.0 confidence.
    dup_bundle = prereads[("duplicate", "2026-12-12")]
    dup_ref = dup_bundle["ref_to_key"]

    async def dup_snap(payload, timeout):
        questions = payload["questions"]
        if "intent" in questions:
            return _answers(payload, {"intent": "tick", "habit": "multiple", "day": "2026-12-11", "count": "one"}, 1.0)
        include = {f"inc_{dup_ref['reading_daily']}", f"inc_{dup_ref['walk']}"}
        return _answers(payload, {q: "include" if q in include else "exclude" for q in questions}, 1.0)

    monkeypatch.setattr(decisions, "send", dup_snap)
    dup_row = asyncio.run(bench.evaluate_fast(dup_multi, dup_bundle, live=True))
    assert dup_row["actual"] == {"status": "fallback"} and dup_row["reason"] == "ambiguous_habit_name"
    assert dup_row["correct"] is True and dup_row["confident_wrong"] is False
