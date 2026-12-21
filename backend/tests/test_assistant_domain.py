"""Habit, Time Goal and settings reads and proposals (ADR 0028)."""
import asyncio
import datetime as dt
import json
from threading import Event
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.core.time import today_in_tz, utc_now
from app.db.session import get_db, get_engine
from app.models.activity import ActivityState
from app.models.battle_plan import Task, TaskStatus
from app.models.task_type import TaskType
from app.models.time_goal import TimeGoal
from app.services import assistant_domain_proposals as proposals
from app.services import assistant_storage
from app.services.assistant_agent import build_agent, task_read_context, translate_events
from app.services.assistant_domain_proposals import (
    ProposeHabitTicksArgs,
    ProposeSettingArgs,
    ProposeTimeGoalArgs,
)
from app.services.assistant_domain_reads import (
    ReadHabitsArgs,
    ReadTimeGoalsArgs,
    habit_weeks,
    preread_habits,
    read_habits,
    read_settings,
    read_time_goals,
)
from app.services.recurrence import habits
from tests.test_assistant import decode, isolated_assistant  # noqa: F401
from tests.test_assistant_tracking import scripted
from tests.test_checklist_item_habits import create_routine, items
from tests.test_habits import create, day, occurrence_for, row, states, week

TODAY = today_in_tz("UTC")


def conversation():
    key, run = str(uuid4()), str(uuid4())
    assistant_storage.create(key, [])
    assistant_storage.begin(key, run, "Explicit change", "deterministic")
    return key, run


def draft(kind, args, *, completed=True, device=None, now=None):
    key, run = conversation()
    result = proposals.propose(kind, args, key, run, utc_now(), device=device, now=now)
    if completed:
        assistant_storage.capture(run, "Confirm below.", {}, None, "completed")
    return result


def ticks(*changes, count=None):
    return ProposeHabitTicksArgs.model_validate({"changes": [
        {"template_id": key, "date": {"kind": "absolute", "date": on.isoformat()}, "action": action,
         **({"item_id": item} if item else {}), **({"count": count} if count is not None else {})}
        for key, on, action, item in changes]})


def confirm(client, proposal):
    return client.post(f"/assistant/domain-proposals/{proposal['proposal_id']}/confirm")


def completions():
    with Session(get_engine()) as db:
        return db.scalar(select(func.count()).select_from(Task).where(Task.status == TaskStatus.completed))


# Habits ---------------------------------------------------------------------------------

def test_read_habits_reports_habit_periods_without_not_due_days(client):
    key = create(client)
    result = read_habits(ReadHabitsArgs(week=day(3).isoformat()))
    habit = next(h for h in result["habits"] if h["template_id"] == key)
    assert result["kind"] == "habits" and result["week_start"] == day(0).isoformat()
    assert [(p["date"], p["state"], p["outcome"]) for p in habit["periods"]] == [
        (day(i).isoformat(), "missed", "Missed") for i in (0, 2, 4)]
    assert habit["total"] == {"done": 0, "target": 3, "unit": "days", "tone": "missed"}
    assert read_habits(ReadHabitsArgs(week=(TODAY + dt.timedelta(days=14)).isoformat()))["error"]
    with pytest.raises(ValidationError):
        ReadHabitsArgs(week="next_week")


@pytest.mark.parametrize("today,displayed,expected", [
    ("2026-12-23", None, ["2026-12-21"]),
    ("2026-12-21", None, ["2026-12-14", "2026-12-21"]),  # Monday: yesterday is last week.
    ("2026-12-23", "2026-12-09", ["2026-12-07", "2026-12-21"]),
    ("2026-12-21", "2026-12-02", ["2026-11-30", "2026-12-14", "2026-12-21"]),
    ("2026-12-23", "2026-12-28", ["2026-12-21"]),  # A future displayed date has nothing to tick.
])
def test_habit_weeks_cover_today_yesterday_and_the_displayed_week(today, displayed, expected):
    weeks = habit_weeks(dt.date.fromisoformat(today), dt.date.fromisoformat(displayed) if displayed else None)
    assert [week.isoformat() for week in weeks] == expected


def test_preread_matches_read_habits_for_each_week(client):
    create(client)
    routine = create_routine(client)
    stretch = items(client, routine)["Stretch"]["id"]
    displayed = TODAY - dt.timedelta(days=14)
    reads = preread_habits(utc_now(), displayed, timeout=5)
    assert [read["week_start"] for read in reads] == [w.isoformat() for w in habit_weeks(TODAY, displayed)]
    for read in reads:
        assert {**read, "read_at": None} == {**read_habits(ReadHabitsArgs(week=read["week_start"])), "read_at": None}
    routine_row = next(h for h in reads[-1]["habits"] if h["template_id"] == routine)
    assert any(item["item_id"] == stretch and item["title"] == "Stretch" for item in routine_row["items"])


def test_preread_deduplicates_weeks_clamped_to_earliest_week_start(client):
    create(client, start_date=TODAY.isoformat(), confirm_backfill=False)
    displayed = TODAY - dt.timedelta(days=21)
    reads = preread_habits(utc_now(), displayed, timeout=5)
    current_monday = (TODAY - dt.timedelta(days=TODAY.weekday())).isoformat()
    assert [read["week_start"] for read in reads] == [current_monday]


def test_habit_proposal_completes_during_calendar_request_cleanup(client, monkeypatch):
    habit = create(client)
    key = client.post("/assistant/conversations", json={"capabilities": ["domain_proposals_v1"]}).json()["conversation_id"]
    run = str(uuid4())
    monkeypatch.setattr(assistant.assistant_task_operations, "TASK_ADMISSION_SECONDS", 1)

    async def scenario():
        app = FastAPI()
        app.include_router(assistant.router)
        loop = asyncio.get_running_loop()
        admitted = asyncio.Event()
        finish = Event()

        @app.get("/google-calendar")
        def calendar(db=Depends(get_db)):
            loop.call_soon_threadsafe(admitted.set)
            assert finish.wait(5)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
            async with asyncio.TaskGroup() as requests:
                async def reply(*args, **kwargs):
                    yield "domain_proposal", proposals.propose(
                        "habit_ticks", ticks((habit, day(2), "tick", None)), key, run, utc_now())
                    yield "text_delta", {"text": "Confirm below."}
                    requests.create_task(api.get("/google-calendar"))
                    async with asyncio.timeout(5):
                        await admitted.wait()
                    finish.set()

                monkeypatch.setattr(assistant, "agent_events", reply)
                return await api.post(f"/assistant/conversations/{key}/messages",
                                      json={"message": "Tick Wednesday", "run_id": run})

    response = asyncio.run(scenario())
    events = decode(response)
    assert [kind for kind, _ in events] == ["started", "domain_proposal", "text_delta", "completed"], response.text
    saved = client.get(f"/assistant/conversations/{key}").json()["attempts"][0]
    assert (saved["status"], saved["answer"], saved["domain_proposals"][0]["status"]) == ("completed", "Confirm below.", "pending")
    assert states(row(week(client), habit))[2] == "missed"
    assert confirm(client, events[1][1]).json()["status"] == "applied"
    assert states(row(week(client), habit))[2] == "met"


def test_habit_tick_needs_completed_response_then_applies_once(client):
    key = create(client)
    proposal = draft("habit_ticks", ticks((key, day(2), "tick", None)), completed=False)
    change = proposal["changes"][0]
    assert proposal["applier"] == "server" and proposal["status"] == "pending"
    assert (change["before"]["state"], change["after"]["state"]) == ("missed", "met")
    assert any("backdated" in note for note in proposal["notes"])
    assert states(row(week(client), key))[2] == "missed"
    blocked = confirm(client, proposal)
    assert blocked.status_code == 409 and blocked.json()["status"] == "pending"

    assistant_storage.capture(proposal["run_id"], "Confirm below.", {}, None, "completed")
    first = confirm(client, proposal)
    assert first.status_code == 200 and first.json()["status"] == "applied", first.text
    assert states(row(week(client), key))[2] == "met"
    repeated = confirm(client, proposal)
    assert repeated.status_code == 200 and repeated.json()["receipt"] == first.json()["receipt"]
    assert completions() == 1


@pytest.mark.parametrize(("frequency", "on"), [("daily", TODAY), ("weekly", day(0)), ("monthly", day(1))])
def test_quota_proposal_adds_and_removes_same_day_sessions_once(client, frequency, on):
    key = create(client, title="Read", mode="quota", frequency=frequency, weekdays=[], quota_count=2)
    path = f"/habits/{key}/days/{on.isoformat()}"
    assert client.post(path).status_code == 200  # One session from the endpoint MCP uses.

    def count_on_day():
        return row(week(client, on), key)["days"][on.weekday()]["count"]

    for action, initial, final, title in [("tick", 1, 4, "Add"), ("untick", 4, 1, "Remove")]:
        proposal = draft("habit_ticks", ticks((key, on, action, None), count=3))
        assert proposal["title"] == f"{title} 3 Habit sessions"
        change, = proposal["changes"]
        assert change["before"]["count"] == initial and change["after"] == {"count": final}
        assert change["summary"].endswith(f"sessions {initial} → {final}")
        assert count_on_day() == initial

        previous = client.get("/change-history").json()["items"]
        response = confirm(client, proposal)
        assert response.status_code == 200, response.text
        assert response.json()["receipt"]["changes"] == [change["summary"]]
        assert count_on_day() == final
        assert confirm(client, proposal).json()["receipt"] == response.json()["receipt"]
        assert count_on_day() == final
        entry, *older = client.get("/change-history").json()["items"]
        assert previous == older
        assert entry["source"] == "assistant" and not entry["needs_review"]
        assert "Read" in str(entry) and len(entry["details"]) >= 3


@pytest.mark.parametrize("count", [0, -1, 15, True, 1.0, "2"])
def test_habit_repeat_counts_must_be_bounded_integers(count):
    with pytest.raises(ValidationError, match="count"):
        ticks((1, day(0), "tick", None), count=count)


def test_habit_repeat_counts_share_the_proposal_limit():
    changes = ((1, day(0), "tick", None), (1, day(1), "tick", None))
    ticks(*changes, count=7)
    with pytest.raises(ValidationError, match="at most 14"):
        ticks(*changes, count=8)


def test_habit_repeat_counts_require_a_quota_series_and_one_entry_per_day(client):
    scheduled = create(client)
    routine = create_routine(client)
    stretch = items(client, routine)["Stretch"]["id"]
    quota = create(client, mode="quota", weekdays=[], quota_count=2)
    checklist_tick = routine, day(1), "tick", stretch
    quota_tick = quota, day(0), "tick", None
    for change in [(scheduled, day(0), "tick", None), checklist_tick]:
        with pytest.raises(ValueError, match="Only quota Habits"):
            draft("habit_ticks", ticks(change, count=2))
    for change in [checklist_tick, quota_tick]:
        with pytest.raises(ValueError, match="only once"):
            draft("habit_ticks", ticks(change, change))

    assert client.post(f"/habits/{quota}/days/{day(0).isoformat()}").status_code == 200
    assert client.post(f"/habits/{quota}/days/{day(1).isoformat()}").status_code == 200
    with pytest.raises(ValueError, match=r"removals \(2\) exceed the recorded session count \(1\)"):
        draft("habit_ticks", ticks((quota, day(0), "untick", None), count=2))


def test_quota_proposal_is_stale_when_its_same_day_count_changed(client):
    key = create(client, mode="quota", weekdays=[], quota_count=4)
    changes = ((key, day(0), "tick", None), (key, day(1), "untick", None))
    path = f"/habits/{key}/days/{day(1).isoformat()}"
    for _ in range(2):
        assert client.post(path).status_code == 200
    proposal = draft("habit_ticks", ticks(*changes, count=2))
    assert proposal["title"] == "Change 4 Habit sessions"
    assert client.post(path).status_code == 200  # The day still has enough sessions to remove two.

    response = confirm(client, proposal)
    assert response.status_code == 409 and response.json()["status"] == "stale"
    assert [cell["count"] for cell in row(week(client), key)["days"][:2]] == [0, 3]


def test_daily_quota_untick_targets_the_tracker_shown_in_the_review(client):
    key = create(client, mode="quota", frequency="daily", weekdays=[], quota_count=3)
    for i, count in [(0, 3), (1, 2)]:
        for _ in range(count):
            assert client.post(f"/habits/{key}/days/{day(i).isoformat()}").status_code == 200
    with Session(get_engine()) as db:
        previous = occurrence_for(db, key, day(0))
        late = db.scalar(select(Task).where(Task.parent_id == previous.task_id, Task.session_index == 3))
        late.completed_at = dt.datetime.combine(day(1), dt.time(12), tzinfo=dt.UTC)
        db.commit()

    proposal = draft("habit_ticks", ticks((key, day(1), "untick", None), count=2))
    response = confirm(client, proposal)
    assert response.status_code == 200 and response.json()["status"] == "applied"
    assert [cell["count"] for cell in row(week(client), key)["days"][:2]] == [3, 0]


def test_untick_and_checklist_item_tick(client):
    key = create(client)
    client.post(f"/habits/{key}/days/{day(0).isoformat()}")
    untick = draft("habit_ticks", ticks((key, day(0), "untick", None)))
    assert untick["changes"][0]["after"]["state"] == "missed"
    assert confirm(client, untick).status_code == 200
    assert states(row(week(client), key))[0] == "missed"

    routine = create_routine(client)
    stretch = items(client, routine)["Stretch"]["id"]
    proposal = draft("habit_ticks", ticks((routine, day(1), "tick", stretch)))
    assert proposal["changes"][0]["label"] == "Morning routine · Stretch"
    assert any("never completes" in note for note in proposal["notes"])
    assert confirm(client, proposal).status_code == 200
    habit = row(week(client), routine)
    item = next(i for i in habit["items"] if i["item_id"] == stretch)
    assert item["days"][1]["state"] == "met" and states(habit)[1] == "missed"


def test_habit_proposals_reject_unrecordable_changes(client):
    key = create(client)
    client.post(f"/habits/{key}/days/{day(2).isoformat()}")
    for changes, message in [
        ([(key, day(2), "tick", None)], "already Met"),
        ([(key, day(1), "tick", None)], r"no recordable Habit Period \(Not due\)"),
        ([(key, day(0), "untick", None)], "not ticked"),
        ([(key, day(0), "tick", None), (key, day(0), "tick", None)], "only once"),
        ([(key, TODAY + dt.timedelta(days=7), "tick", None)], "Future"),
        ([(999, day(0), "tick", None)], "read_habits"),
    ]:
        with pytest.raises(ValueError, match=message):
            draft("habit_ticks", ticks(*changes))


def test_changed_habit_is_stale_and_nothing_is_applied(client):
    key = create(client)
    proposal = draft("habit_ticks", ticks((key, day(2), "tick", None)))
    client.post(f"/habits/{key}/days/{day(2).isoformat()}")
    client.delete(f"/habits/{key}/days/{day(2).isoformat()}")
    client.post(f"/habits/{key}/days/{day(2).isoformat()}")
    response = confirm(client, proposal)
    assert response.status_code == 409 and response.json()["status"] == "stale"
    assert client.get(f"/assistant/domain-proposals/{proposal['proposal_id']}").json()["status"] == "stale"
    assert completions() == 1


@pytest.mark.parametrize("mode", ["scheduled", "quota"])
def test_later_failure_rolls_back_every_tick_and_the_claim(client, monkeypatch, mode):
    if mode == "quota":
        key = create(client, mode="quota", weekdays=[], quota_count=2)
        args = ticks((key, day(0), "tick", None), count=2)
        initial_states = ["empty", "empty", "empty"]
    else:
        key = create(client)
        args = ticks((key, day(0), "tick", None), (key, day(2), "tick", None))
        initial_states = ["missed", "not_due", "missed"]
    proposal = draft("habit_ticks", args)
    original, calls = habits.tick, []

    def failing(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise RuntimeError("fault after the first tick")
        return original(*args, **kwargs)

    monkeypatch.setattr(habits, "tick", failing)
    with pytest.raises(RuntimeError):
        proposals.confirm(proposal["proposal_id"])
    assert completions() == 0
    assert proposals.get(proposal["proposal_id"])["status"] == "pending"

    def rejecting(*args, **kwargs):
        calls.append(args)
        if len(calls) == 4:
            raise ValueError("Restore the archived Task before changing its Habit history")
        return original(*args, **kwargs)

    monkeypatch.setattr(habits, "tick", rejecting)
    response = confirm(client, proposal)
    assert response.status_code == 422 and response.json()["status"] == "rejected"
    assert completions() == 0
    assert states(row(week(client), key))[:3] == initial_states


def test_dismissed_and_expired_proposals_cannot_be_confirmed(client):
    key = create(client)
    dismissed = draft("habit_ticks", ticks((key, day(2), "tick", None)))
    assert client.post(f"/assistant/domain-proposals/{dismissed['proposal_id']}/dismiss").json()["status"] == "dismissed"
    assert confirm(client, dismissed).json()["status"] == "dismissed"
    expired = draft("habit_ticks", ticks((key, day(2), "tick", None)), now=utc_now() - dt.timedelta(minutes=16))
    assert confirm(client, expired).json()["status"] == "expired"
    assert client.get(f"/assistant/domain-proposals/{uuid4()}").status_code == 404
    assert completions() == 0


# Time Goals -----------------------------------------------------------------------------

def task_type(name):
    with Session(get_engine()) as db:
        row = TaskType(name=name)
        db.add(row); db.commit()
        return row.id


def goal_read(goal_id):
    return next(g for g in read_time_goals(ReadTimeGoalsArgs())["goals_in_week"] if g["goal_id"] == goal_id)


def test_time_goal_create_retarget_replace_and_delete(client):
    kind = task_type("Exercise")
    created = draft("time_goal", ProposeTimeGoalArgs(action="create", task_type_path="exercise", target_minutes=240))
    assert created["changes"][0]["summary"].startswith("New Time Goal: 4 h per week of Exercise")
    goal_id = confirm(client, created).json()["receipt"]["goal_id"]
    current = goal_read(goal_id)
    assert (current["lifecycle"], current["current_target_minutes"], current["task_type_id"]) == ("active", 240, kind)
    assert current["period"]["outcome"] == "in_progress"

    retarget = draft("time_goal", ProposeTimeGoalArgs(action="change_target", goal_id=goal_id, target_minutes=300))
    next_monday = TODAY + dt.timedelta(days=7 - TODAY.weekday())
    assert retarget["changes"][0]["effective_date"] == next_monday.isoformat()
    assert confirm(client, retarget).status_code == 200
    assert goal_read(goal_id)["next_target_minutes"] == 300 and goal_read(goal_id)["current_target_minutes"] == 240

    replaced = draft("time_goal", ProposeTimeGoalArgs(action="replace", goal_id=goal_id, unit="day", target_minutes=30))
    receipt = confirm(client, replaced).json()["receipt"]
    lifecycle = {g["goal_id"]: g["lifecycle"] for g in read_time_goals(ReadTimeGoalsArgs())["all_goals"]}
    assert lifecycle == {goal_id: "ended", receipt["goal_id"]: "active"}

    deleted = draft("time_goal", ProposeTimeGoalArgs(action="delete", goal_id=receipt["goal_id"]))
    assert any("removes the goal" in note for note in deleted["notes"])
    assert confirm(client, deleted).status_code == 200
    with Session(get_engine()) as db:
        assert db.get(TimeGoal, receipt["goal_id"]) is None and db.get(TimeGoal, goal_id).end_date == TODAY


def test_time_goal_arguments_and_staleness(client):
    task_type("Reading")
    with pytest.raises(ValidationError, match="requires goal_id"):
        ProposeTimeGoalArgs(action="change_target", target_minutes=10)
    with pytest.raises(ValidationError, match="does not accept"):
        ProposeTimeGoalArgs(action="delete", goal_id=1, target_minutes=10)
    with pytest.raises(ValueError, match="No existing Task Type"):
        draft("time_goal", ProposeTimeGoalArgs(action="create", task_type_path="Nope", target_minutes=10))
    goal_id = confirm(client, draft("time_goal", ProposeTimeGoalArgs(
        action="create", task_type_path="Reading", target_minutes=60))).json()["receipt"]["goal_id"]
    with pytest.raises(ValueError, match="identical"):
        draft("time_goal", ProposeTimeGoalArgs(action="replace", goal_id=goal_id, target_minutes=60))
    proposal = draft("time_goal", ProposeTimeGoalArgs(action="change_target", goal_id=goal_id, target_minutes=90))
    assert client.patch(f"/time-goals/{goal_id}/target", json={"target_minutes": 45}).status_code == 204
    assert confirm(client, proposal).json()["status"] == "stale"


# Settings -------------------------------------------------------------------------------

def test_read_settings_reports_zone_and_device_report():
    report = read_settings({"focus_keep_awake": True, "inactivity_prompts": {"enabled": True, "threshold_minutes": 60},
                            "planned_block_reminders": {"enabled": False, "lead_minutes": 5}, "unknown": 1})
    assert report["reporting_timezone"] == {"value": "UTC", "scope": "all devices"}
    assert report["device"]["status"] == "reported" and report["device"]["focus_keep_awake"] is True
    assert report["device"]["inactivity_prompts"] == {"enabled": True, "threshold_minutes": 60}
    assert read_settings(None)["device"]["status"] == "not_reported"


def test_reporting_time_zone_is_server_confirmed(client):
    proposal = draft("setting", ProposeSettingArgs(setting="reporting_timezone", timezone="Asia/Singapore"))
    assert proposal["changes"][0]["summary"] == "Reporting Time Zone: UTC → Asia/Singapore"
    assert confirm(client, proposal).json()["receipt"]["reporting_timezone"] == "Asia/Singapore"
    with Session(get_engine()) as db:
        assert db.get(ActivityState, 1).reporting_timezone == "Asia/Singapore"
    with pytest.raises(ValueError, match="already"):
        draft("setting", ProposeSettingArgs(setting="reporting_timezone", timezone="Asia/Singapore"))
    with pytest.raises(ValueError, match="IANA"):
        draft("setting", ProposeSettingArgs(setting="reporting_timezone", timezone="Mars/Base"))


def test_device_settings_are_applied_by_the_device(client):
    device = {"daily_reminders": {"planning": {"enabled": False, "time": "09:00"}}}
    proposal = draft("setting", ProposeSettingArgs(setting="day_planning_reminder", enabled=True, time="08:30"), device=device)
    assert proposal["applier"] == "device"
    assert proposal["device_change"] == {"setting": "day_planning_reminder", "enabled": True, "time": "08:30"}
    assert proposal["changes"][0]["summary"] == "Day planning reminder: Off → On at 08:30"
    response = confirm(client, proposal)
    assert response.status_code == 409 and "device" in response.json()["message"]
    unknown = draft("setting", ProposeSettingArgs(setting="inactivity_prompts", threshold_minutes=30))
    assert unknown["changes"][0]["before"] is None and unknown["changes"][0]["summary"] == "Inactivity check-ins: after 30 min idle"
    with pytest.raises(ValueError, match="already"):
        draft("setting", ProposeSettingArgs(setting="focus_keep_awake", enabled=True), device={"focus_keep_awake": True})
    for invalid in [{"setting": "focus_keep_awake", "timezone": "UTC"}, {"setting": "planned_block_reminders", "lead_minutes": 7},
                    {"setting": "inactivity_prompts", "threshold_minutes": 5}, {"setting": "day_review_reminder"}]:
        with pytest.raises(ValidationError):
            ProposeSettingArgs.model_validate(invalid)


# Agent and stream -----------------------------------------------------------------------

def tool_call(name, args):
    return AIMessage(content="", tool_calls=[{"id": "c1", "name": name, "args": args}], response_metadata={"finish_reason": "tool_calls"})


def run_graph(model, context):
    async def collect():
        token = task_read_context.set(context)
        try:
            graph = build_agent(model)
            return [e async for e in translate_events(graph.astream_events({"messages": [HumanMessage("x")]}, version="v2"))]
        finally:
            task_read_context.reset(token)
    return asyncio.run(collect())


def test_proposal_tool_streams_the_reviewed_session_count(client):
    quota = create(client, mode="quota", weekdays=[], quota_count=2)
    key, run = conversation()
    context = {"conversation_id": key, "run_id": run, "sent_at": utc_now(), "domain_proposals": True}
    model = scripted(tool_call("propose_habit_ticks", {"changes": [
        {"template_id": quota, "date": {"kind": "day_offset", "days": -1}, "action": "tick", "count": 3}
    ]}), AIMessage(content="Confirm below.", response_metadata={"finish_reason": "stop"}))
    events = run_graph(model, context)
    proposal = next(value for kind, value in events if kind == "domain_proposal")
    assert proposal["title"] == "Add 3 Habit sessions"
    change, = proposal["changes"]
    assert change["date"] == (TODAY - dt.timedelta(days=1)).isoformat() and change["after"] == {"count": 3}
    assert completions() == 0


@pytest.mark.parametrize("enabled", [True, False])
def test_proposal_tools_are_bound_only_with_the_capability(enabled):
    key, run = conversation()
    context = {"conversation_id": key, "run_id": run, "sent_at": utc_now(), "domain_proposals": enabled,
               "device_settings": {"focus_keep_awake": False}}
    # Without the capability the proposal is rejected; a "confirm below" reply would then trip the #299 guard.
    reply = "Confirm below." if enabled else "I can't change that setting from here."
    model = scripted(tool_call("propose_setting", {"setting": "focus_keep_awake", "enabled": True}),
                     AIMessage(content=reply, response_metadata={"finish_reason": "stop"}))
    events = run_graph(model, context)
    kinds = [k for k, _ in events]
    assert ("domain_proposal" in kinds) == enabled
    assert ("read_error" in kinds) != enabled
    if enabled:
        card = next(v for k, v in events if k == "domain_proposal")
        assert card["device_change"] == {"setting": "focus_keep_awake", "enabled": True}
        assert card["changes"][0]["before"] == {"enabled": False}


def test_read_settings_tool_uses_the_device_report():
    model = scripted(tool_call("read_settings", {}), AIMessage(content="Done.", response_metadata={"finish_reason": "stop"}))
    events = run_graph(model, {"device_settings": {"focus_keep_awake": True}})
    assert "read_error" not in [k for k, _ in events]
    assert model.script == []


@pytest.mark.parametrize("capable", [True, False])
def test_stream_negotiates_and_relays_domain_proposals(client, monkeypatch, capable):
    seen = {}

    async def fake(messages, snapshots, tracking=None):
        context = task_read_context.get()
        seen.update(context)
        if context["domain_proposals"]:
            result = proposals.propose("setting", ProposeSettingArgs(setting="focus_keep_awake", enabled=True),
                                       context["conversation_id"], context["run_id"], context["sent_at"],
                                       device=context["device_settings"])
            yield "domain_proposal", result
        yield "text_delta", {"text": "Confirm below."}

    monkeypatch.setattr(assistant, "agent_events", fake)
    created = client.post("/assistant/conversations", json={"capabilities": ["domain_proposals_v1"] if capable else []}).json()
    assert ("domain_proposals_v1" in created["capabilities"]) == capable
    key = created["conversation_id"]
    events = decode(client.post(f"/assistant/conversations/{key}/messages", json={
        "message": "Keep my screen awake in Focus", "run_id": str(uuid4()),
        "device_settings": {"focus_keep_awake": False, "inactivity_prompts": {"enabled": True, "threshold_minutes": 60}}}))
    kinds = [k for k, _ in events]
    assert seen["device_settings"]["focus_keep_awake"] is False
    if capable:
        assert kinds == ["started", "domain_proposal", "text_delta", "completed"]
        card = events[1][1]
        assert card["kind"] == "setting" and card["conversation_id"] == key and json.dumps(card)
    else:
        assert kinds == ["started", "text_delta", "completed"]
