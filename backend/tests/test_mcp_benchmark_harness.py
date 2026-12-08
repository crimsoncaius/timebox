"""Pure parts of the MCP benchmark harness: anchor tokens and snapshot comparison."""

import datetime as dt
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from scripts.mcp_benchmark.clock import Anchor, resolve
from scripts.mcp_benchmark.environment import CaseEnvironment
from scripts.mcp_benchmark.proxy import LOST_WRITE, lost_write_error
from scripts.mcp_benchmark.runner import ClaudeCodeAgent, HarnessError, Turn, check_host_timeouts, run_episode
from scripts.mcp_benchmark.snapshot import diff, normalize

ANCHOR = Anchor(dt.date(2026, 12, 2))
IDS = {"task": {"blog": 7}, "tt": {"deep": 3}, "series": {"run": 2}, "item": {}, "project": {}, "subtask": {},
       "block": {}, "actual": {}, "activity": {}, "goal": {}}


def test_anchor_is_a_wednesday_at_half_past_ten_local():
    assert ANCHOR.instant.isoformat() == "2026-12-02T10:30:00+08:00"
    assert ANCHOR.week_start == dt.date(2026, 11, 30)
    with pytest.raises(ValueError, match="next Wednesday is 2026-12-09"):
        Anchor(dt.date(2026, 12, 3))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{today}", "2026-12-02"),
        ("{today+9}", "2026-12-11"),
        ("{week_start-28}", "2026-11-02"),
        ("due {today+9:long}", "due Friday 11 December"),
        ("{month}", "2026-12"),
        ("{month-1}-10T09:00", "2026-11-10T09:00"),
        ("Which days in {month-1:name}?", "Which days in November?"),
        ("{now-10m}", "2026-12-02T10:20:00+08:00"),
        ("{task:blog}", 7),
        ("task {task:blog} on {today}", "task 7 on 2026-12-02"),
    ],
)
def test_tokens_resolve_against_the_anchor(text, expected):
    assert resolve(text, ANCHOR, IDS) == expected


def test_month_tokens_cross_the_year_boundary():
    january = Anchor(dt.date(2027, 1, 6))
    assert resolve(["{month-1}", "{month-1:name}", "{month+1}"], january) == ["2026-12", "December", "2027-02"]


def test_nested_values_resolve_and_unknown_tokens_fail():
    value = {"args": {"task_id": "{task:blog}", "days": ["{today-1}", 5]}}
    assert resolve(value, ANCHOR, IDS) == {"args": {"task_id": 7, "days": ["2026-12-01", 5]}}
    with pytest.raises(ValueError):
        resolve("{yesterday}", ANCHOR)


def test_normalize_names_fixture_records_and_diff_reports_changes():
    before = {
        "task": {"7": {"title": "Write launch blog post", "task_type_id": 3, "project_id": None}},
        "series": {"2": {"habit_checklist_item_ids": [], "task_type_id": 3}},
        "habit_tick": {},
    }
    after = {
        "task": {"7": {"title": "Write launch blog post", "task_type_id": None, "project_id": None},
                 "41": {"title": "New", "task_type_id": 3, "project_id": None}},
        "series": {"2": {"habit_checklist_item_ids": [], "task_type_id": 3}},
        "habit_tick": {"2:-:2026-12-02": {"series_id": 2, "item_id": None, "day": "2026-12-02", "sessions": 1}},
    }
    a, b = normalize(before, IDS), normalize(after, IDS)
    assert a["task"]["@task:blog"]["task_type_id"] == "@tt:deep"
    assert diff(a, b) == [
        {"entity": "habit_tick", "key": "@series:run:-:2026-12-02", "change": "created",
         "fields": {"series_id": "@series:run", "item_id": None, "day": "2026-12-02", "sessions": 1}},
        {"entity": "task", "key": "#41", "change": "created",
         "fields": {"title": "New", "task_type_id": "@tt:deep", "project_id": None}},
        {"entity": "task", "key": "@task:blog", "change": "changed", "fields": {"task_type_id": ["@tt:deep", None]}},
    ]


def test_lost_write_error_matches_the_server_wording():
    assert lost_write_error("record_habit") == {
        "content": [{"type": "text", "text": f"Error executing tool record_habit: {LOST_WRITE}"}],
        "isError": True,
    }


@pytest.mark.parametrize("completed_on_first_turn", [True, False])
def test_simulated_user_clarifies_an_open_choice_and_stops_after_completion(tmp_path, monkeypatch, completed_on_first_turn):
    case = {"id": "practice", "family": "habit", "split": "dev", "category": "write",
            "turns": ["I practiced twice on {today:long}."],
            "clarification": {"mentions": ["habit", "time"], "reply": "Count the habit."},
            "expect": {"max_calls": 0, "state": {"created": [{"entity": "habit_tick", "fields": {"sessions": 2}}]}}}
    done = {"habit_tick": {"2": {"series_id": 2, "sessions": 2}}}
    snapshots = iter([{}, done if completed_on_first_turn else {}, done])
    env = SimpleNamespace(now=ANCHOR.instant, proxy=SimpleNamespace(turn=0), calls=[], snapshot=lambda: next(snapshots),
                          backend_elapsed=lambda: 0.0)
    monkeypatch.setattr("scripts.mcp_benchmark.runner.CaseEnvironment", lambda *args, **kwargs: nullcontext(env))
    first = "Habit counted. Log time too?" if completed_on_first_turn else "Count the habit or log time?"
    replies = iter([first, "Counted it."])
    agent = SimpleNamespace(send=lambda text, deadline: Turn(text=next(replies)))
    result = run_episode(case, 0, lambda *args: agent, SimpleNamespace(anchor=ANCHOR, ids=IDS), set(), tmp_path,
                         fixture_clock=True)
    assert result["passed"] and not result["soft"]["auto_confirmed"]
    assert result["user_turns"][0].endswith("I practiced twice on Wednesday 2 December.")
    assert result["user_turns"][1:] == ([] if completed_on_first_turn else ["Count the habit."])


def test_backdated_switch_uses_elapsed_backend_time_after_host_sleep(tmp_path, monkeypatch):
    start = dt.datetime.fromisoformat("2026-12-02T10:30:03+08:00")
    case = {"id": "switch", "family": "tracking", "split": "dev", "category": "write",
            "turns": ["Switch to the checkout bug starting ten minutes ago."],
            "expect": {"max_calls": 1, "state": {"created": [{"entity": "actual_block", "fields": {
                "start_at": {"$instant": "{now-10m}", "tolerance_minutes": 3}}}]}}}
    seen = dt.datetime.fromisoformat("2026-12-02T10:46:13+08:00")
    applied = seen - dt.timedelta(minutes=10)
    end = dt.datetime.fromisoformat("2026-12-02T02:46:22+00:00")
    template = SimpleNamespace(anchor=ANCHOR, ids=IDS)
    env = CaseEnvironment(template)
    env.now = start
    env.proxy = SimpleNamespace(turn=0, calls=[])
    snapshots = iter([{}, {"actual_block": {"1": {"start_at": applied.isoformat()}}}])
    monkeypatch.setattr(env, "snapshot", lambda: next(snapshots))
    monkeypatch.setattr(env, "api", lambda method, path: {"server_at": end.isoformat()})
    monkeypatch.setattr("scripts.mcp_benchmark.runner.CaseEnvironment", lambda *args, **kwargs: nullcontext(env))
    agent = SimpleNamespace(send=lambda text, deadline: Turn(text="Switched tracking."))
    result = run_episode(case, 0, lambda *args: agent, template, set(), tmp_path)
    assert result["passed"], result["failures"]
    assert result["backend_clock"]["elapsed_seconds"] == 979


def test_host_idle_timeout_on_an_answered_call_is_a_harness_error(tmp_path):
    agent = ClaudeCodeAgent("model", "http://mcp.test", tmp_path, tmp_path / "t.jsonl")
    message = 'MCP server "timebox" tool "delete_time_goal" sent no response or progress for 1022s; aborting'
    turn = agent.parse([
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "u1", "name": "mcp__timebox__delete_time_goal", "input": {}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "u1", "is_error": True, "content": [{"type": "text", "text": message}]}]}},
        {"type": "result", "session_id": "s", "usage": {}},
    ])
    assert turn.host_timeouts == [("delete_time_goal", 1022)]
    answered = [{"tool": "delete_time_goal", "started": 100.0, "finished": 100.4}]
    with pytest.raises(HarnessError, match="likely host sleep"):
        check_host_timeouts(turn.host_timeouts, answered)
    # A server that really hung is the model's environment, so the episode is still graded.
    check_host_timeouts(turn.host_timeouts, [{"tool": "delete_time_goal", "started": 100.0, "finished": 1200.0}])
    check_host_timeouts(turn.host_timeouts, [{"tool": "delete_time_goal", "started": 100.0}])
