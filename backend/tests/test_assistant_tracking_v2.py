"""Tracking Proposal schema 2: links, backfill, past edits, Untracked Gaps and combined proposals."""

import asyncio
import datetime as dt
import json
from uuid import uuid4

import pytest
from langchain_core.messages import HumanMessage
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.db.session import get_engine
from app.models.battle_plan import Task, TaskStatus
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.services import assistant_reviews, assistant_storage, assistant_tracking
from app.services import assistant_tracking_v2 as v2
from app.services.assistant_agent import build_agent, translate_events
from app.services.assistant_gaps import ReadUntrackedGapsArgs, day_gaps, read_untracked_gaps
from app.services.assistant_sessions import conversations
from app.services.assistant_tracking_v2 import (
    Point,
    ProposalError,
    ProposeActualBlockChangeArgs,
    ProposeTrackingV2Args,
    TrackingProposalV2,
    propose,
    propose_change,
    resolve_interval,
    validate_proposal,
)
from tests.test_assistant import decode, isolated_assistant  # noqa: F401 -- autouse fixture
from tests.test_assistant_loop import answer, call
from tests.test_assistant_tracking import scripted

SGT = "Asia/Singapore"
NY = "America/New_York"


def sgt(day, hour, minute=0, month=9):
    return dt.datetime(2026, month, day, hour, minute, tzinfo=dt.timezone(dt.timedelta(hours=8))).astimezone(dt.UTC)


def z(value: dt.datetime) -> str:
    return value.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def world():
    """Task Types, Tasks, a Planned Block and recorded Actual Blocks on Friday 25 September (Singapore)."""
    with Session(get_engine()) as db:
        work, meals, reading = TaskType(name="Work"), TaskType(name="Meals"), TaskType(name="Reading")
        db.add_all([work, meals, reading, TaskType(name="unspecified")])
        db.flush()
        report = Task(title="Write report", task_type_id=work.id)
        done = Task(title="Old task", task_type_id=work.id, status=TaskStatus.completed, completed_at=sgt(25, 10))
        untyped = Task(title="Untyped task")
        gone = Task(title="Deleted task", deleted_at=sgt(20, 9))
        db.add_all([report, done, untyped, gone])
        db.flush()
        day = Day(date=dt.date(2026, 9, 25))
        yesterday = Day(date=dt.date(2026, 9, 24))
        db.add_all([day, yesterday])
        db.flush()
        # 14:00-15:00 local, linked to the report; 16:00-17:00 local, unlinked.
        plan = TimeBlock(lane=BlockLane.planned, day_id=day.id, start_minute=14 * 60, end_minute=15 * 60,
                         task_type_id=work.id, task_id=report.id, name="Report block")
        later = TimeBlock(lane=BlockLane.planned, day_id=day.id, start_minute=16 * 60, end_minute=17 * 60,
                          task_type_id=reading.id, name="Reading block")
        old = TimeBlock(lane=BlockLane.planned, day_id=yesterday.id, start_minute=9 * 60, end_minute=10 * 60,
                        task_type_id=work.id)
        # Actuals: 09:00-11:00 work, 12:00-12:30 meals, 13:00-now reading would be running when wanted.
        morning = TimeBlock(lane=BlockLane.actual, task_type_id=work.id, start_at=sgt(25, 9), end_at=sgt(25, 11),
                            name="Deep work", note="private note")
        lunch = TimeBlock(lane=BlockLane.actual, task_type_id=meals.id, start_at=sgt(25, 12), end_at=sgt(25, 12, 30))
        db.add_all([plan, later, old, morning, lunch])
        db.commit()
        ids = dict(work=work.id, meals=meals.id, reading=reading.id, report=report.id, done=done.id,
                   untyped=untyped.id, gone=gone.id, plan=plan.id, later=later.id, old=old.id,
                   morning=morning.id, lunch=lunch.id)
    context = {"reporting_timezone": SGT, "task_types": [
        {"id": ids["work"], "path": "Work"}, {"id": ids["meals"], "path": "Meals"}, {"id": ids["reading"], "path": "Reading"}]}
    return ids, context


def running(type_id, start):
    with Session(get_engine()) as db:
        row = TimeBlock(lane=BlockLane.actual, task_type_id=type_id, start_at=start)
        db.add(row)
        db.commit()
        return row.id


# ----------------------------------------------------------------------------------------------------- time resolution


@pytest.mark.parametrize("start, end, duration, date, sent, expected", [
    # "from 2 to 3" at 16:00: the afternoon, the most recent past interval.
    (Point(hour=2), Point(hour=3), None, None, sgt(25, 16), (sgt(25, 14), sgt(25, 15))),
    # At 04:00 the most recent 2-3 is the one that just ended.
    (Point(hour=2), Point(hour=3), None, None, sgt(25, 4), (sgt(25, 2), sgt(25, 3))),
    # "yesterday 2 to 3": the latest pair on that date.
    (Point(hour=2), Point(hour=3), None, dt.date(2026, 9, 24), sgt(25, 16), (sgt(24, 14), sgt(24, 15))),
    # Crossing midnight from the stated start date.
    (Point(hour=11, meridiem="pm"), Point(hour=1, meridiem="am"), None, dt.date(2026, 9, 24), sgt(25, 16),
     (sgt(24, 23), sgt(25, 1))),
    (Point(hour=11, meridiem="pm"), Point(hour=1, meridiem="am"), None, None, sgt(25, 16), (sgt(24, 23), sgt(25, 1))),
    (Point(hour=9), None, 45, None, sgt(25, 16), (sgt(25, 9), sgt(25, 9, 45))),
    (Point(minutes_ago=90), Point(minutes_ago=30), None, None, sgt(25, 16), (sgt(25, 14, 30), sgt(25, 15, 30))),
])
def test_backfill_intervals_resolve_in_reporting_time_zone(start, end, duration, date, sent, expected):
    assert resolve_interval(start, end or Point(), duration, date, sent, SGT) == expected


def test_backfill_interval_rejects_future_and_daylight_saving_gaps():
    with pytest.raises(ProposalError, match="future"):
        resolve_interval(Point(hour=15), Point(hour=17), None, dt.date(2026, 9, 25), sgt(25, 16), SGT)
    # 2026-03-08 02:30 does not exist in New York; 01:00-03:30 still resolves (2.5 wall hours, 1.5 real hours).
    sent = dt.datetime(2026, 3, 8, 12, tzinfo=dt.UTC)
    with pytest.raises(ProposalError):
        resolve_interval(Point(hour=2, minute=30, meridiem="am"), Point(hour=4, meridiem="am"), None,
                         dt.date(2026, 3, 8), sent, NY)
    start, end = resolve_interval(Point(hour=1, meridiem="am"), Point(hour=3, minute=30, meridiem="am"), None,
                                  dt.date(2026, 3, 8), sent, NY)
    assert end - start == dt.timedelta(hours=1, minutes=30)
    # Fall back: 01:30 occurs twice; the first occurrence (EDT) is used, consistently.
    sent = dt.datetime(2026, 11, 1, 12, tzinfo=dt.UTC)
    start, end = resolve_interval(Point(hour=1, minute=30, meridiem="am"), Point(), 60, dt.date(2026, 11, 1), sent, NY)
    assert start == dt.datetime(2026, 11, 1, 5, 30, tzinfo=dt.UTC)


# ------------------------------------------------------------------------------------------------------------ backfill


def test_backfill_into_a_gap_with_note_and_overlap_explained(world):
    ids, context = world
    ok = propose(ProposeTrackingV2Args(action="backfill", task_type_paths=["Reading"], hour=11, end_hour=12,
                                       note="  chapter 3 "), sgt(25, 16), context)["proposal"]
    assert (ok["schema_version"], ok["action"], ok["start"], ok["end"]) == (2, "backfill", z(sgt(25, 11)), z(sgt(25, 12)))
    assert (ok["note"], ok["note_mode"], ok["target"], ok["at"]) == ("chapter 3", "replace", None, None)
    overlap = propose(ProposeTrackingV2Args(action="backfill", task_type_paths=["Reading"], hour=10, end_hour=11, end_minute=30),
                      sgt(25, 16), context)
    assert f"Actual Block {ids['morning']}" in overlap["error"] and "Untracked Gap" in overlap["error"]
    running(ids["reading"], sgt(25, 15))
    into_running = propose(ProposeTrackingV2Args(action="backfill", task_type_paths=["Meals"], hour=3, minute=30,
                                                 end_hour=4, meridiem="pm", end_meridiem="pm"), sgt(25, 16), context)
    assert "running" in into_running["error"]


def test_backfill_adopts_an_ended_planned_block_and_its_task(world):
    ids, context = world
    p = propose(ProposeTrackingV2Args(action="backfill", planned_block_id=ids["plan"]), sgt(25, 16), context)["proposal"]
    assert (p["start"], p["end"]) == (z(sgt(25, 14)), z(sgt(25, 15)))
    assert p["task_types"] == [{"id": ids["work"], "path": "Work"}]
    assert p["task"] == {"id": ids["report"], "title": "Write report"} and p["block_name"] == "Report block"
    assert p["planned_block"]["id"] == ids["plan"] and p["planned_block"]["task"]["id"] == ids["report"]
    # Partial times within the plan are allowed; its own Task Type is enforced.
    part = propose(ProposeTrackingV2Args(action="backfill", planned_block_id=ids["plan"], hour=2, minute=15, end_hour=3),
                   sgt(25, 16), context)["proposal"]
    assert part["start"] == z(sgt(25, 14, 15))
    wrong = propose(ProposeTrackingV2Args(action="backfill", planned_block_id=ids["plan"], task_type_paths=["Meals"]),
                    sgt(25, 16), context)
    assert "keeps its own Task Type" in wrong["error"]
    not_ended = propose(ProposeTrackingV2Args(action="backfill", planned_block_id=ids["later"]), sgt(25, 16, 30), context)
    assert "not ended" in not_ended["error"]
    apart = propose(ProposeTrackingV2Args(action="backfill", planned_block_id=ids["plan"], hour=11, end_hour=12),
                    sgt(25, 16), context)
    assert "must overlap" in apart["error"]


def test_backfill_task_links_respect_completion_and_task_type(world):
    ids, context = world
    p = propose(ProposeTrackingV2Args(action="backfill", task_id=ids["report"], hour=11, end_hour=11, end_minute=45),
                sgt(25, 16), context)["proposal"]
    assert p["task_types"] == [{"id": ids["work"], "path": "Work"}] and p["block_name"] == "Write report"
    # Work recorded before a Task Completion may link to it; after it, the Task needs reopening.
    before = propose(ProposeTrackingV2Args(action="backfill", task_id=ids["done"], hour=8, end_hour=8, end_minute=30),
                     sgt(25, 16), context)
    assert "proposal" in before
    after = propose(ProposeTrackingV2Args(action="backfill", task_id=ids["done"], hour=11, end_hour=11, end_minute=30),
                    sgt(25, 16), context)
    assert "reopen" in after["error"]
    assert "unspecified" == propose(ProposeTrackingV2Args(action="backfill", task_id=ids["untyped"], hour=11, end_hour=12),
                                           sgt(25, 16), context)["proposal"]["task_types"][0]["path"]
    assert "Only active tasks" in propose(ProposeTrackingV2Args(action="backfill", task_id=ids["gone"], hour=11, end_hour=12),
                                          sgt(25, 16), context)["error"]
    assert "No Battle Plan Task" in propose(ProposeTrackingV2Args(action="backfill", task_id=999, hour=11, end_hour=12),
                                            sgt(25, 16), context)["error"]


# ---------------------------------------------------------------------------------------------------------- live track


def test_live_track_links_a_task_or_adopts_todays_planned_block(world):
    ids, context = world
    linked = propose(ProposeTrackingV2Args(action="track", task_id=ids["report"]), sgt(25, 13), context)["proposal"]
    assert (linked["action"], linked["task"]["id"], linked["block_name"], linked["at"]) == ("track", ids["report"], "Write report", None)
    adopted = propose(ProposeTrackingV2Args(action="track", planned_block_id=ids["later"], minutes_ago=5), sgt(25, 16, 10), context)["proposal"]
    assert adopted["planned_block"]["id"] == ids["later"] and adopted["task_types"][0]["path"] == "Reading"
    assert adopted["at"] == z(sgt(25, 16, 5))
    assert "already ended" in propose(ProposeTrackingV2Args(action="track", planned_block_id=ids["plan"]), sgt(25, 16), context)["error"]
    assert "Today" in propose(ProposeTrackingV2Args(action="track", planned_block_id=ids["later"]), sgt(24, 16), context)["error"]
    assert "backfill" in propose(ProposeTrackingV2Args(action="track", task_type_paths=["Work"], end_hour=3), sgt(25, 16), context)["error"]
    stop = propose(ProposeTrackingV2Args(action="stop", minutes_ago=5), sgt(25, 16), context)["proposal"]
    assert (stop["action"], stop["task_types"], stop["at"]) == ("stop", [], z(sgt(25, 15, 55)))


# ------------------------------------------------------------------------------------------------ edits of past blocks


def test_boundary_requires_negotiation_and_two_consecutive_ended_blocks(world):
    ids, context = world
    fields = dict(action="move_boundary", actual_block_id=ids["morning"], next_actual_block_id=ids["lunch"],
                  at_hour=11, at_minute=50)
    with pytest.raises(ValidationError):
        v2.arguments_schemas(context)[1](**fields)
    context["tracking_boundary_v1"] = True
    schema = v2.arguments_schemas(context)[1]
    with Session(get_engine()) as db:
        def propose_pair(**updates):
            return propose_change(schema(**(fields | updates)), sgt(25, 16), context, db)

        assert "error" in propose_pair()
        db.get(TimeBlock, ids["morning"]).end_at = sgt(25, 12)
        db.flush()
        assert "proposal" in propose_pair()
        assert "error" in propose_pair(at_hour=12, at_minute=0)
        assert "error" in propose_pair(at_hour=12, at_minute=30)
        assert "error" in propose_pair(note="unrelated")
        db.get(TimeBlock, ids["lunch"]).end_at = None
        db.flush()
        assert "error" in propose_pair()


def change(context, sent=None, **arguments):
    return propose_change(ProposeActualBlockChangeArgs(**arguments), sent or sgt(25, 16), context)


def test_edit_moves_edges_near_the_original_and_rejects_overlap(world):
    ids, context = world
    p = change(context, action="edit", actual_block_id=ids["morning"], start_hour=8, minute=0, end_hour=11, end_minute=30)["proposal"]
    assert (p["action"], p["start"], p["end"]) == ("edit", z(sgt(25, 8)), z(sgt(25, 11, 30)))
    assert p["target"]["id"] == ids["morning"] and p["target"]["end_at"] == z(sgt(25, 11))
    assert "private note" not in json.dumps(v2.model_result({"proposal": p}))
    overlap = change(context, action="edit", actual_block_id=ids["morning"], end_hour=12, end_minute=15)
    assert f"Actual Block {ids['lunch']}" in overlap["error"]
    assert "future" in change(context, action="edit", actual_block_id=ids["lunch"], date="2026-09-26", start_hour=12)["error"]
    assert "Nothing would change" in change(context, action="edit", actual_block_id=ids["lunch"])["error"]
    assert "before the block's end" in change(context, action="edit", actual_block_id=ids["lunch"], start_hour=13)["error"]
    moved = change(context, action="edit", actual_block_id=ids["lunch"], date="yesterday", start_hour=12, end_hour=12, end_minute=40)["proposal"]
    assert (moved["start"], moved["end"]) == (z(sgt(24, 12)), z(sgt(24, 12, 40)))


def test_edit_fields_notes_and_task_links(world):
    ids, context = world
    p = change(context, action="edit", actual_block_id=ids["lunch"], task_type_path="Reading", block_name=" Novel ",
               note="Good chapter", note_mode="append")["proposal"]
    assert (p["task_types"][0]["path"], p["block_name"], p["note"], p["note_mode"], p["start"], p["end"]) == (
        "Reading", "Novel", "Good chapter", "append", None, None)
    linked = change(context, action="edit", actual_block_id=ids["lunch"], task_id=ids["report"])["proposal"]
    assert linked["task"]["id"] == ids["report"] and linked["task_types"] == []
    cleared = change(context, action="edit", actual_block_id=ids["morning"], clear_note=True, clear_block_name=True)["proposal"]
    assert cleared["clear"] == ["block_name", "note"] and cleared["note"] is None
    assert "not both" in change(context, action="edit", actual_block_id=ids["morning"], note="x", clear_note=True)["error"]
    assert "clear_note" in change(context, action="edit", actual_block_id=ids["morning"], note="  ")["error"]
    assert "No recorded Actual Block" in change(context, action="edit", actual_block_id=ids["plan"], block_name="x")["error"]


def test_split_and_delete(world):
    ids, context = world
    p = change(context, action="split", actual_block_id=ids["morning"], at_hour=10, task_type_path="Reading")["proposal"]
    assert (p["action"], p["at"], p["task_types"][0]["path"]) == ("split", z(sgt(25, 10)), "Reading")
    assert "inside the block" in change(context, action="split", actual_block_id=ids["morning"], at_hour=11)["error"]
    assert "at_hour" in change(context, action="split", actual_block_id=ids["morning"])["error"]
    gone = change(context, action="delete", actual_block_id=ids["lunch"])["proposal"]
    assert gone["target"]["id"] == ids["lunch"] and gone["task_types"] == []
    now_running = running(ids["reading"], sgt(25, 15))
    assert "running" in change(context, action="delete", actual_block_id=now_running)["error"]
    assert "ended" in change(context, action="split", actual_block_id=now_running, at_hour=15, at_minute=30)["error"]
    assert "no end yet" in change(context, action="edit", actual_block_id=now_running, end_hour=16)["error"]
    renamed = change(context, action="edit", actual_block_id=now_running, block_name="Book")["proposal"]
    assert renamed["target"]["end_at"] is None


# -------------------------------------------------------------------------------------------- schema and replay


def test_schema_2_shapes_are_enforced_and_schema_1_still_validates(world):
    ids, context = world
    p = propose(ProposeTrackingV2Args(action="backfill", task_type_paths=["Reading"], hour=11, end_hour=12), sgt(25, 16), context)["proposal"]
    assert validate_proposal(p) == p
    for bad in ({"start": None}, {"target": p and {"id": 1, "start_at": p["start"], "end_at": None, "name": None,
                                                    "task_type": {"id": 1, "path": "Work"}, "task": None}},
                {"at": p["start"]}, {"note": "x"}, {"clear": ["note"]}, {"start": "2026-09-25T11:00:00+08:00"},
                {"schema_version": 3}):
        with pytest.raises(ValidationError):
            TrackingProposalV2.model_validate({**p, **bad})
    v1 = assistant_tracking.propose(assistant_tracking.ProposeTrackingArgs(action="stop"), sgt(25, 16), context)["proposal"]
    assert validate_proposal(v1)["schema_version"] == 1


@pytest.mark.parametrize("make", [
    lambda ids, ctx: propose(ProposeTrackingV2Args(action="backfill", task_id=ids["report"], date="yesterday", hour=23,
                                                   end_hour=0, end_minute=30, note="late"), sgt(25, 16), ctx),
    lambda ids, ctx: change(ctx, action="edit", actual_block_id=ids["morning"], start_hour=8, end_hour=11, end_minute=30,
                            task_type_path="Reading", note="n", note_mode="append"),
    lambda ids, ctx: change(ctx, action="split", actual_block_id=ids["morning"], at_hour=10, at_minute=15, block_name="B"),
    lambda ids, ctx: propose(ProposeTrackingV2Args(action="track", planned_block_id=ids["later"], minutes_ago=5), sgt(25, 16, 10), ctx),
])
def test_replayed_schema_2_call_reproduces_the_proposal(world, make):
    ids, context = world
    original = make(ids, context)["proposal"]
    call_message, result = v2.replay_proposal(original, "call-1")
    [replayed] = call_message.tool_calls
    sent = dt.datetime.fromisoformat(original["proposed_at"].replace("Z", "+00:00"))
    if replayed["name"] == "propose_tracking":
        again = propose(ProposeTrackingV2Args.model_validate(replayed["args"]), sent, context)["proposal"]
    else:
        again = propose_change(ProposeActualBlockChangeArgs.model_validate(replayed["args"]), sent, context)["proposal"]
    keys = ("action", "task_types", "block_name", "task", "at", "start", "end", "note", "note_mode", "clear", "target")
    assert {k: again[k] for k in keys} == {k: original[k] for k in keys}
    assert "not have been confirmed" in json.loads(result.content)["status"]
    # Schema 1's replay entry point delegates.
    assert assistant_tracking.replay_proposal(original, "call-1")[0].tool_calls[0]["name"] == replayed["name"]


# ------------------------------------------------------------------------------------------------------ Untracked Gaps


def test_day_gaps_match_the_day_rule():
    a, b = sgt(25, 0), sgt(26, 0)
    blocks = [(sgt(25, 9), sgt(25, 10)), (sgt(25, 10, 10), sgt(25, 11)), (sgt(25, 12), sgt(25, 13)), (sgt(25, 15), None)]
    now = sgt(25, 17)
    # 10:00-10:10 is under 15 minutes; nothing before 09:00; the running block reaches now.
    assert day_gaps(blocks, a, b, now, today=True) == [(sgt(25, 11), sgt(25, 12)), (sgt(25, 13), sgt(25, 15))]
    ended = blocks[:3]
    assert day_gaps(ended, a, b, now, today=True)[-1] == (sgt(25, 13), now)
    assert day_gaps(ended, a, b, now, today=False) == [(sgt(25, 11), sgt(25, 12))]
    # A block crossing in from yesterday starts the Day at midnight.
    assert day_gaps([(sgt(24, 23), sgt(25, 1)), (sgt(25, 2), sgt(25, 3))], a, b, now, today=False) == [(sgt(25, 1), sgt(25, 2))]
    assert day_gaps([], a, b, now, today=True) == []


def test_read_untracked_gaps_over_a_range(world, monkeypatch):
    from app.core.config import get_settings
    from app.services import assistant_gaps

    monkeypatch.setattr(assistant_gaps, "reporting_settings", lambda db, settings: type("S", (), {"app_timezone": SGT})())
    ids, _ = world
    result = read_untracked_gaps(ReadUntrackedGapsArgs(when={"start": "2026-09-24", "end": "2026-09-26"}), now=sgt(25, 13))
    assert get_settings() and result["future_dates_excluded"] is True
    assert [d["date"] for d in result["days"]] == ["2026-09-24", "2026-09-25"]
    assert result["days"][0]["gaps"] == []
    today = result["days"][1]
    assert [(g["start_at"], g["end_at"], g["minutes"]) for g in today["gaps"]] == [
        ("2026-09-25T11:00:00+08:00", "2026-09-25T12:00:00+08:00", 60),
        ("2026-09-25T12:30:00+08:00", "2026-09-25T13:00:00+08:00", 30)]
    assert today["untracked_minutes"] == 90
    assert "62" in read_untracked_gaps(ReadUntrackedGapsArgs(when={"period": "last_n_days", "n": 63}), now=sgt(25, 13))["error"]


# ------------------------------------------------------------------------------------- the graph and the stream route


def run_graph(model, tracking):
    async def collect():
        return [item async for item in translate_events(build_agent(model, tracking).astream_events(
            {"messages": [HumanMessage("Log lunch earlier and add a task")]}, version="v2"))]
    return asyncio.run(collect())


def test_v2_conversation_offers_both_tracking_tools_and_combined_proposals(world, monkeypatch):
    ids, context = world
    from app.services import assistant_agent

    monkeypatch.setattr(assistant_agent.assistant_task_operations, "propose",
                        lambda *args: {"proposal_id": "t", "operation_id": "o"})
    assistant_agent.task_read_context.set({"conversation_id": "c", "run_id": "r", "sent_at": sgt(25, 16), "zone": SGT})
    tracking = {"sent_at": sgt(25, 16), "context": context, "v2": True}
    together = call("propose_tracking", {"action": "backfill", "task_type_paths": ["Reading"], "hour": 11, "end_hour": 12}, 0)
    together.tool_calls.append({"id": "call-1", "name": "propose_task_changes", "args": {
        "operations": [{"op": "create_task", "ref": "new", "title": "Follow up"}]}})
    events = run_graph(scripted(together, answer()), tracking)
    assert [v["action"] for k, v in events if k == "tracking_proposal"] == ["backfill"]
    assert [k for k, _ in events if k == "task_proposal"] == ["task_proposal"]
    # Two Tracking Proposals in one batch are rejected before either runs.
    twice = call("propose_tracking", {"action": "stop"}, 0)
    twice.tool_calls.append({"id": "call-1", "name": "propose_actual_block_change", "args": {"action": "delete", "actual_block_id": ids["lunch"]}})
    events = run_graph(scripted(twice, answer()), tracking)
    assert not any(k == "tracking_proposal" for k, _ in events)
    assert len([k for k, _ in events if k == "read_error"]) == 2
    # Edits arrive as tracking_proposal events too.
    events = run_graph(scripted(call("propose_actual_block_change", {"action": "delete", "actual_block_id": ids["lunch"]}), answer()), tracking)
    assert [v["action"] for k, v in events if k == "tracking_proposal"] == ["delete"]


def test_schema_1_conversation_keeps_the_live_only_tool(world):
    _, context = world
    seen = []

    class Model:
        def bind_tools(self, tools):
            seen.append([t.name for t in tools])
            return self

    build_agent(Model(), {"sent_at": sgt(25, 16), "context": context})
    assert "propose_actual_block_change" not in seen[0] and "propose_tracking" in seen[0]
    build_agent(Model(), {"sent_at": sgt(25, 16), "context": context, "v2": True})
    assert "propose_actual_block_change" in seen[1]


@pytest.mark.parametrize("capabilities", [["tracking_proposal_v1"], ["tracking_proposal_v1", "tracking_proposal_v2"]])
def test_route_negotiates_schema_2_and_carries_both_proposals(client, world, monkeypatch, capabilities):
    ids, context = world
    seen = {}

    async def fake(messages, snapshots, tracking=None, **kwargs):
        seen["tracking"] = tracking
        result = propose(ProposeTrackingV2Args(action="backfill", task_type_paths=["Reading"], hour=11, end_hour=12),
                         tracking["sent_at"], tracking["context"])
        yield "tracking_proposal", result["proposal"]
        yield "text_delta", {"text": "Confirm below."}

    monkeypatch.setattr(assistant, "agent_events", fake)
    monkeypatch.setattr(assistant, "tracking_context", lambda: context)
    created = client.post("/assistant/conversations", json={"capabilities": capabilities}).json()
    assert created["capabilities"] == capabilities
    key, run = created["conversation_id"], str(uuid4())
    events = decode(client.post(f"/assistant/conversations/{key}/messages", json={"message": "lunch", "run_id": run}))
    assert seen["tracking"]["v2"] == ("tracking_proposal_v2" in capabilities)
    if "tracking_proposal_v2" not in capabilities:
        # A schema 2 card never reaches a client that did not negotiate it.
        assert events[-1][0] == "failed"
        return
    assert [k for k, _ in events] == ["started", "tracking_proposal", "text_delta", "completed"]
    client.post(f"/assistant/conversations/{key}/runs/{run}/ack")
    conversations.items.clear()
    _, call_message, _, _ = conversations.get(key).messages
    assert call_message.tool_calls[0]["args"]["action"] == "backfill"


@pytest.mark.parametrize("action", ["backfill", "delete"])
def test_review_later_never_executes_past_changes(action):
    with Session(get_engine()) as db:
        kind = TaskType(name="Reading")
        db.add(kind)
        db.commit()
        type_id = kind.id
    now = dt.datetime.now(dt.UTC)
    shape = ({"task_types": [{"id": type_id, "path": "Reading"}], "start": z(now - dt.timedelta(hours=2)),
              "end": z(now - dt.timedelta(hours=1))} if action == "backfill" else
             {"task_types": [], "target": {"id": 1, "start_at": z(now - dt.timedelta(hours=2)), "end_at": z(now - dt.timedelta(hours=1)),
                                           "name": None, "task_type": {"id": type_id, "path": "Reading"}, "task": None}})
    proposal = TrackingProposalV2(proposal_id=str(uuid4()), action=action, proposed_at=z(now),
                                  expires_at=z(now + dt.timedelta(minutes=15)), reporting_timezone=SGT, **shape).model_dump()
    conversation, run = str(uuid4()), str(uuid4())
    assistant_storage.create(conversation, ["tracking_proposal_v1", "tracking_proposal_v2"])
    assistant_storage.begin(conversation, run, "I read earlier", "test")
    assistant_reviews.configure(run, "review_later")
    assistant_storage.capture(run, "", {}, None, "completed", proposal=proposal)
    result = assistant_reviews.execute_run(run)
    assert result["status"] == "not_recorded" and "confirmation" in result["message"]
    with Session(get_engine()) as db:
        assert db.query(TimeBlock).count() == 0
