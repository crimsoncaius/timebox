from __future__ import annotations

import datetime as dt
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.db.session import get_engine
from app.models.battle_plan import RecurrenceOccurrence, RecurringTemplate, Task
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.services import assistant_changes, assistant_series_changes, assistant_storage
from app.services.assistant_agent import build_agent, translate_events
from tests.test_assistant import decode, isolated_assistant  # noqa: F401
from tests.test_assistant_loop import answer, call
from tests.test_assistant_planning import CAPABILITY, NOW, confirm, stage
from tests.test_assistant_tracking import scripted


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(assistant_changes, "utc_now", lambda: NOW)
    monkeypatch.setattr(assistant_series_changes, "utc_now", lambda: NOW)


def offset(days):
    return {"kind": "day_offset", "days": days}


def create(*, mode="scheduled", frequency="daily", start=0, options=None, **cadence):
    return {"action": "create_series", "title": "Practice", "rule": {
        "mode": mode, "frequency": frequency, "start_date": offset(start), **cadence,
    }, "options": options or {}}


def test_preview_and_confirm_backdated_quota_creation_once(client):
    command = create(mode="quota", start=-2, quota_count=2, cycle_limit=3, options={"track_as_habit": True})
    arguments = assistant_series_changes.PreviewRecurrenceArgs.model_validate({"rule": command["rule"]})
    preview = assistant_series_changes._read_preview(arguments)
    assert preview["past_cycles"] == 2 and preview["past_tasks"] == 4
    assert [window["start"] for window in preview["upcoming"]] == [NOW.date().isoformat()]

    proposal = stage(command, completed=False)
    assert "Backfill 2 past periods and 4 past Tasks" in proposal["details"]
    assert "Create 3 Quota Trackers" in proposal["details"]
    assert "Create 6 Session Tasks" in proposal["details"]
    with Session(get_engine()) as db:
        assert db.scalar(select(RecurringTemplate)) is None
        assert db.scalar(select(Task)) is None
        db.add(RecurringTemplate(title="Other series", mode="scheduled", frequency="daily", start_date=NOW.date(),
                                 generation_start_date=NOW.date()))
        db.commit()
    assert confirm(client, proposal)["status"] == "draft"
    assistant_storage.capture(proposal["originating_run_id"], "", {}, [], "completed")
    receipt = confirm(client, proposal)
    assert receipt["status"] == "applied"
    assert confirm(client, proposal) == receipt
    with Session(get_engine()) as db:
        assert db.scalar(select(RecurringTemplate).where(RecurringTemplate.title == "Practice")).track_as_habit
        assert db.scalar(select(func.count()).select_from(Task)) == 9
        assert db.scalar(select(func.count()).select_from(RecurrenceOccurrence).where(RecurrenceOccurrence.skipped)) == 2


def test_quota_checklists_are_refused_before_review(client):
    checklist = {"checklist_titles": ["Journal"]}
    with pytest.raises(ValueError, match="Checklist Items require a scheduled"):
        stage(create(mode="quota", quota_count=2, options=checklist))
    assert confirm(client, stage(create(mode="quota", quota_count=2)))["status"] == "applied"
    with Session(get_engine()) as db:
        series_id = db.scalars(select(RecurringTemplate.id)).one()
    for fields in (checklist, {"habit_checklist_item_ids": [1]}):
        with pytest.raises(ValueError, match="Checklist Items require a scheduled"):
            stage({"action": "patch_series", "series_id": series_id, "set": fields})


def test_active_series_edit_reviews_generated_plan_changes_and_stales_on_conflict(client):
    original = stage(create(cycle_limit=3, options={"preplanning_schedule": {"slots": [
        {"start_minute": 540, "end_minute": 600},
    ]}}))
    with Session(get_engine()) as db:
        assert db.scalar(select(TimeBlock)) is None and db.scalar(select(Day)) is None
    assert confirm(client, original)["status"] == "applied"
    with Session(get_engine()) as db:
        row = db.scalars(select(RecurringTemplate)).one()
        series_id, slot_key = row.id, row.preplanning_slots[0].slot_key
        work = TaskType(name="work")
        db.add(work)
        db.commit()
        type_id = work.id
    change = {"action": "patch_series", "series_id": series_id, "set": {
        "title": "Piano practice", "description": "Sight-read.\nLog the piece.", "task_type_id": type_id,
        "urgency": "high", "importance": "medium", "preplanning_schedule": {"slots": [
            {"key": slot_key, "start_minute": 660, "end_minute": 720},
        ]},
    }}
    proposal = stage(change)
    assert "Update inherited fields on 3 existing Tasks or Subtasks" in proposal["details"]
    assert sum(line.startswith("Move generated Planned Block") for line in proposal["details"]) == 3
    with Session(get_engine()) as db:
        assert db.get(RecurringTemplate, series_id).title == "Practice"
        assert set(db.scalars(select(TimeBlock.start_minute))) == {540}
        day = db.scalar(select(Day).where(Day.date == NOW.date()))
        db.add(TimeBlock(day_id=day.id, lane=BlockLane.planned, task_type_id=type_id,
                         start_minute=660, end_minute=720))
        db.commit()
    assert confirm(client, proposal)["status"] == "stale"
    fresh = stage(change)
    assert f"Occupied slot · {NOW.date()} 11:00–12:00" in fresh["details"]
    assert confirm(client, fresh)["status"] == "applied"
    with Session(get_engine()) as db:
        tasks = list(db.scalars(select(Task)))
        assert all(task.title == "Piano practice" and task.task_type_id == type_id for task in tasks)
        assert all(task.description == "Sight-read.\nLog the piece." and task.urgency == "high" and task.importance == "medium"
                   for task in tasks)
        assert set(db.scalars(select(TimeBlock.start_minute))) == {660}


def test_cadence_and_habit_edit_preserves_completed_occurrence_and_updates_checklist(client):
    assert confirm(client, stage(create(options={"checklist_titles": ["Warmup", "Sight reading"]})))["status"] == "applied"
    with Session(get_engine()) as db:
        row = db.scalars(select(RecurringTemplate)).one()
        series_id, sight_id = row.id, row.checklist_items[1].id
        completed = db.scalar(select(Task).where(Task.parent_id.is_(None), Task.deadline_date == NOW.date()))
        completed.status = "completed"
        completed_id = completed.id
        db.commit()
    change = {"action": "patch_series", "series_id": series_id, "set": {
        "interval": 2, "checklist_titles": ["Warmup", "Sight reading", "Cool down"],
        "track_as_habit": True, "habit_checklist_item_ids": [sight_id],
    }}
    proposal = stage(change)
    assert "Track Checklist Items as Habits · Sight reading" in proposal["details"]
    assert any(line.startswith("Remove ") and line.endswith("Task Occurrences") for line in proposal["details"])
    assert any(line.startswith("Create ") and line.endswith("Task Occurrences") for line in proposal["details"])
    assert confirm(client, proposal)["status"] == "applied"
    with Session(get_engine()) as db:
        row = db.get(RecurringTemplate, series_id)
        assert row.interval == 2 and row.track_as_habit
        assert [item.track_as_habit for item in row.checklist_items] == [False, True, False]
        assert db.get(Task, completed_id).status == "completed"


def test_renaming_the_first_duplicate_checklist_item_keeps_both_links(client):
    assert confirm(client, stage(create(options={"checklist_titles": ["Read", "Read"]})))["status"] == "applied"
    with Session(get_engine()) as db:
        row = db.scalars(select(RecurringTemplate)).one()
        series_id, before = row.id, [item.id for item in row.checklist_items]
    proposal = stage({"action": "patch_series", "series_id": series_id,
                      "set": {"checklist_titles": ["Read novel", "Read"]}})
    assert not any("Remove the Checklist Item link" in line for line in proposal["details"])
    assert confirm(client, proposal)["status"] == "applied"
    with Session(get_engine()) as db:
        saved = db.get(RecurringTemplate, series_id).checklist_items
        assert [(item.id, item.title) for item in saved] == list(zip(before, ["Read novel", "Read"]))


def test_resume_paused_series_only_after_confirmation(client):
    assert confirm(client, stage(create()))["status"] == "applied"
    with Session(get_engine()) as db:
        row = db.scalars(select(RecurringTemplate)).one()
        series_id = row.id
        assistant_series_changes.templates.pause_template(db, series_id, assistant_series_changes.get_settings(),
                                                         now=NOW - dt.timedelta(days=2))
    proposal = stage({"action": "resume_series", "series_id": series_id})
    assert "Status · active" in proposal["details"]
    assert any("Excuse due to pause" in line for line in proposal["details"])
    with Session(get_engine()) as db:
        assert db.get(RecurringTemplate, series_id).status == "paused"
        assert db.scalar(select(Task)) is None
    assert confirm(client, proposal)["status"] == "applied"
    with Session(get_engine()) as db:
        assert db.get(RecurringTemplate, series_id).status == "active"
        assert db.scalar(select(func.count()).select_from(Task)) > 0


def test_preview_then_series_proposal_streams_through_existing_card(client, monkeypatch):
    command = create(cycle_limit=1)
    command["rule"]["start_date"] = {"kind": "absolute", "date": NOW.date().isoformat()}

    async def fake(messages, snapshots, **kwargs):
        model = scripted(call("read_recurrence_preview", {"rule": command["rule"]}),
                         call("propose_planning_change", {"change": command}, index=1), answer())
        async for item in translate_events(build_agent(model).astream_events({"messages": messages}, version="v2"), snapshots):
            yield item
        assert model.script == []

    monkeypatch.setattr(assistant, "agent_events", fake)
    conversation = client.post("/assistant/conversations", json={"capabilities": [CAPABILITY]}).json()
    events = decode(client.post(f"/assistant/conversations/{conversation['conversation_id']}/messages",
                                json={"message": "Create a series after previewing the rule", "run_id": str(uuid4())}))
    assert not [event for kind, event in events if kind == "read_error"]
    proposal, = [event for kind, event in events if kind == "planning_proposal"]
    assert proposal["action"] == "create_series"
    assert confirm(client, proposal)["status"] == "applied"
