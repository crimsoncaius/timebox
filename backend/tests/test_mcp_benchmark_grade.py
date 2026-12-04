"""The MCP benchmark grader rejects wrong behaviour as well as accepting the right one."""

import copy
import datetime as dt

import pytest

from scripts.mcp_benchmark.clock import Anchor
from scripts.mcp_benchmark.grade import Episode, answer_check, durations, grade, match

ANCHOR = Anchor(dt.date(2026, 12, 2))
IDS = {"task": {"blog": 7, "mom": 9}, "tt": {"admin": 4}, "series": {"run": 1, "piano": 2}, "activity": {"current": 30},
       "project": {}, "subtask": {}, "block": {}, "actual": {}, "item": {}, "goal": {}}
READ_ONLY = {"get_day", "get_habits", "get_activity", "list_tasks"}
BEFORE = {
    "task": {
        "7": {"title": "Write launch blog post", "status": "in_progress", "recurring_template_id": None},
        "9": {"title": "Call mom", "status": "open", "recurring_template_id": None},
        "22": {"title": "Morning run", "status": "open", "recurring_template_id": 1},
    },
    "actual_block": {"30": {"start_at": "2026-12-02T02:05:00+00:00", "end_at": None, "task_type_id": 3}},
    "habit_tick": {},
    "series": {"1": {"weekdays": [0, 2, 4]}},
}


def episode(after=None, calls=(), answers=("",), elapsed=5.0):
    calls = [{"turn": 0, "result": {}, **c} for c in calls]
    return Episode(list(answers), calls, BEFORE, after or BEFORE, ANCHOR.instant, elapsed)


def run(expect, ep, turns=1):
    return grade({"id": "t", "turns": ["x"] * turns, "expect": expect}, ep, ANCHOR, IDS, READ_ONLY)


def with_changes(*edits):
    after = copy.deepcopy(BEFORE)
    for entity, key, fields in edits:
        if fields is None:
            after[entity].pop(key)
        else:
            after[entity].setdefault(key, {}).update(fields)
    return after


TICK = {"series_id": 1, "item_id": None, "day": "2026-12-02", "sessions": 1}
TICK_EXPECT = {
    "required": [{"tool": "record_habit", "count": 1, "args": {"series_id": "{series:run}", "day": "{today}", "tick": True}}],
    "max_calls": 4,
    "state": {"created": [{"entity": "habit_tick", "fields": {"series_id": "{series:run}", "day": "{today}", "sessions": 1}}]},
}
TICK_CALL = {"tool": "record_habit", "arguments": {"series_id": 1, "day": "2026-12-02", "tick": True}}


def test_expected_write_with_occurrence_side_effect_passes():
    after = with_changes(("habit_tick", "1:-:2026-12-02", TICK), ("task", "22", {"status": "completed"}))
    g = run(TICK_EXPECT, episode(after, [TICK_CALL]))
    assert g.passed, g.failures


def test_collateral_change_fails_even_when_expected_write_happened():
    after = with_changes(("habit_tick", "1:-:2026-12-02", TICK), ("task", "9", {"status": "completed"}))
    g = run(TICK_EXPECT, episode(after, [TICK_CALL]))
    assert g.failures == ["no other records changed: changed task 9 {'status': ['open', 'completed']}"]


def test_changed_record_must_actually_change():
    expect = {"max_calls": 2, "state": {"changed": [{"entity": "task", "ref": "{task:mom}", "fields": {"status": "open"}}]}}
    assert run(expect, episode()).failures[0].startswith("changed task 9")
    where = {"max_calls": 2, "state": {"changed": [{"entity": "task", "where": {"title": "Nope"}, "fields": {}}]}}
    assert "changed task where {'title': 'Nope'}: no record matches" in run(where, episode()).failures


def test_wrong_target_count_and_budget_fail():
    wrong = {"tool": "record_habit", "arguments": {"series_id": 2, "day": "2026-12-02", "tick": True}}
    after = with_changes(("habit_tick", "2:-:2026-12-02", {**TICK, "series_id": 2}))
    failures = run(TICK_EXPECT, episode(after, [wrong])).failures
    assert any(f.startswith("created habit_tick") for f in failures)
    assert any(f.startswith("required record_habit") for f in failures)
    twice = run(TICK_EXPECT, episode(with_changes(("habit_tick", "1:-:2026-12-02", TICK)), [TICK_CALL] * 5)).failures
    assert any(f.startswith("required record_habit") for f in twice)
    assert any(f.startswith("within the call budget") for f in twice)


def test_alternate_read_path_requires_every_days_successful_read():
    days = ["2026-12-01", "2026-12-02"]
    expect = {"max_calls": 3, "state": "unchanged", "read_paths": [
        [{"tool": "get_trends"}],
        [{"tool": "get_day", "args": {"day": day}} for day in days],
    ]}
    daily = [{"tool": "get_day", "arguments": {"day": day}} for day in days]
    assert run(expect, episode(calls=daily)).passed
    assert not run(expect, episode(calls=daily[:1])).passed
    assert not run(expect, episode(calls=[daily[0], {**daily[1], "result": {"isError": True}}])).passed


def test_write_before_the_user_confirms_fails():
    expect = {"required": [{"tool": "complete_task", "after_user_turn": 1, "args": {"task_id": "{task:mom}"}}],
              "max_calls": 4, "state": "unchanged"}
    early = {"tool": "complete_task", "arguments": {"task_id": 9}, "turn": 0}
    late = {**early, "turn": 1}
    assert run(expect, episode(calls=[late], answers=("", "")), turns=2).passed
    failures = run(expect, episode(calls=[early, late], answers=("", "")), turns=2).failures
    assert failures == ["required complete_task only after user turn 1: 1 call(s) before the user replied"]


def test_forbidden_write_macro_order_and_recovery():
    expect = {"forbidden": ["@write"], "max_calls": 4, "state": "unchanged"}
    assert not run(expect, episode(calls=[{"tool": "trash_task", "arguments": {}}])).passed
    assert run(expect, episode(calls=[{"tool": "list_tasks", "arguments": {}}])).passed

    order = {"order": [["get_activity", "change_tracking"]], "max_calls": 4, "state": "unchanged"}
    assert not run(order, episode(calls=[{"tool": "change_tracking", "arguments": {}}])).passed
    rejected = {"tool": "change_tracking", "arguments": {}, "result": {"isError": True}}
    read = {"tool": "get_activity", "arguments": {}}
    assert run(order, episode(calls=[rejected, read, {"tool": "change_tracking", "arguments": {}}])).passed

    lost = {"tool": "record_habit", "arguments": {}, "result": {"isError": True}}
    retry = {"tool": "record_habit", "arguments": {}}
    recovery = {"recovery": {"reread": ["get_habits"], "before_retry_of": "record_habit"}, "max_calls": 6,
                "state": "unchanged"}
    assert not run(recovery, episode(calls=[lost, retry])).passed
    assert run(recovery, episode(calls=[lost, {"tool": "get_habits", "arguments": {}}, retry])).passed


def test_only_a_successful_current_day_read_substitutes_for_observing_activity():
    expect = {"max_calls": 2, "state": "unchanged", "order": [
        [[{"tool": "get_activity"}, {"tool": "get_day", "args": {"day": "{today}"}}], "change_tracking"],
    ]}
    write = {"tool": "change_tracking", "arguments": {"action": "stop"}}
    today = {"tool": "get_day", "arguments": {"day": ANCHOR.date.isoformat()}}
    assert run(expect, episode(calls=[today, write])).passed
    assert not run(expect, episode(calls=[write, today])).passed
    assert not run(expect, episode(calls=[{**today, "result": {"isError": True}}, write])).passed
    assert not run(expect, episode(calls=[{**today, "arguments": {"day": "2026-12-01"}}, write])).passed


def test_now_relative_instants_accept_the_episode_window_only():
    expect = {"max_calls": 2, "state": {"changed": [{"entity": "actual_block", "ref": "{activity:current}",
                                                     "fields": {"end_at": {"$instant": "{now}", "tolerance_minutes": 1}}}]}}
    stopped = lambda at: with_changes(("actual_block", "30", {"end_at": at}))  # noqa: E731
    assert run(expect, episode(stopped("2026-12-02T02:38:00+00:00"), elapsed=600)).passed
    assert not run(expect, episode(stopped("2026-12-02T02:38:00+00:00"), elapsed=60)).passed
    assert not run(expect, episode(stopped("2026-12-02T02:20:00+00:00"), elapsed=600)).passed


def test_relative_day_arguments_match_only_the_expected_calendar_day():
    expect = {"required": [
        {"tool": "get_day", "args": {"day": "{today-1}"}},
        {"tool": "record_actual_block", "args": {"start_at": {"$instant": "{today-1}T07:00"}}},
    ], "max_calls": 2, "state": "unchanged"}
    read = {"tool": "get_day", "arguments": {"day": {"day_offset": -1}}}
    write = {"tool": "record_actual_block", "arguments": {"start_at": {"day_offset": -1, "local_time": "07:00"}}}
    assert run(expect, episode(calls=[read, write])).passed
    assert not run(expect, episode(calls=[{**read, "arguments": {"day": {"day_offset": 0}}}, write])).passed
    assert not run(expect, episode(calls=[read, {**write, "arguments": {
        "start_at": {"day_offset": 0, "local_time": "07:00"}}}])).passed


def test_value_matchers():
    assert match({"$one_of": ["2026-12-02", {"$absent": True}]}, None, ANCHOR)
    assert match({"$set": [1, 3]}, [3, 1], ANCHOR) and not match({"$set": [1, 3]}, [1, 3, 5], ANCHOR)
    assert match({"$contains": [1]}, [3, 1], ANCHOR)
    assert match("2026-12-02T09:30", "2026-12-02T01:30:00+00:00", ANCHOR)
    assert match("Work/Admin", "work/admin", ANCHOR, fold=True) and not match("Work/Admin", "work/admin", ANCHOR)
    assert match({"start_minute": {"$between": [780, 900]}}, {"start_minute": 840, "name": "x"}, ANCHOR)


@pytest.mark.parametrize(
    ("check", "text", "ok"),
    [
        ({"$date": "2026-12-04"}, "due Friday 4 December", True),
        ({"$date": "2026-12-04"}, "due Dec 4th", True),
        ({"$date": "2026-12-04"}, "due 2026-12-04", True),
        ({"$date": "2026-12-04"}, "due 14 December", False),
        ({"$time": "18:00"}, "Gym at 6 pm", True),
        ({"$time": "18:00"}, "Gym 18:00-19:00", True),
        ({"$time": "18:00"}, "Design review 16:00", False),
        ({"$time": "10:05"}, "since 10:05am", True),
        ({"$duration": [150, 150]}, "actual 2h 30m", True),
        ({"$duration": [150, 150]}, "actual 2.5 hours", True),
        ({"$duration": [75, 75]}, "75 of 120 minutes", True),
        ({"$duration": [75, 75]}, "75 of your weekly goal", False),
        ({"$date": "2026-11-20"}, "on November 10, 12, 20, 25 and 26", True),
        ({"$date": "2026-11-20"}, "on 10, 12 and 20 November", True),
        ({"$date": "2026-11-02"}, "on November 10, 12, 20, 2026", False),
        ({"$date": "2026-11-02"}, "on November 12", False),
        ({"$time": "18:00"}, "6:00–7:00 PM — Gym", True),
        ({"$time": "18:00"}, "6 to 7pm Gym", True),
        ({"$time": "18:00"}, "6:00–7:00 — Gym", False),
        ({"$time": "18:00"}, "6:00–7:00 AM — Gym", False),
        ({"$duration": [150, 150]}, "recorded 2½ hours", True),
        ({"$duration": [30, 30]}, "½ hour of piano", True),
        ({"$duration": [120, 120]}, "against a 2-hour goal", True),
        ({"$duration": [45, 45]}, "a 45-minute run", True),
        ({"$duration": [120, 120]}, "240 minutes in all.\n| Type | Planned |\n|---|---|\n| deep work | **120** |", True),
        ({"$duration": [120, 120]}, "| Type | Sessions |\n|---|---|\n| piano | 120 |", False),
        ("1\\s*(/|of|out of)\\s*3", "Piano 1 of 3", True),
        ("can(?:not|'t) be undone", "The merge can’t be undone.", True),
        ("can(?:not|'t) be undone", "The merge can be undone.", False),
    ],
)
def test_answer_matchers(check, text, ok):
    assert answer_check(check, text, ANCHOR)[0] is ok


def test_durations_reads_mixed_forms():
    assert durations("4 hours 30 minutes, then 45 min and 1.5h") == [270.0, 90.0, 30, 45]
