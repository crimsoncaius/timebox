from __future__ import annotations

import datetime as dt
from uuid import uuid4

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.db.session import _create_engine, get_engine
from app.models.assistant_change import AssistantChange
from app.models.battle_plan import Project, Task
from app.models.day import Day
from app.models.google_calendar import GoogleCalendarConnection, GoogleCalendarOccurrence
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.services import assistant_calendar, assistant_changes, assistant_storage, google_calendar
from app.services import planned_intervals as plans
from app.services.assistant_agent import build_agent, translate_events
from app.services.assistant_plan import ReadActivityArgs, read_activity
from tests.test_assistant import decode, isolated_assistant  # noqa: F401
from tests.test_assistant_loop import answer, call
from tests.test_assistant_tracking import scripted
from tests.test_google_calendar import event, sync
from tests.test_task_type_merge import category
from tests.test_task_types_api import delete_type

NOW = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)
DAY = {"kind": "day_offset", "days": 1}
CAPABILITY = assistant_changes.CAPABILITY


def stage(command, *, completed=True, key=None):
    if key is None:
        key = str(uuid4())
        assistant_storage.create(key, [CAPABILITY])
    run = str(uuid4())
    assistant_storage.begin(key, run, "Make a planning change", "example")
    args = assistant_changes.ProposePlanningChangeArgs.model_validate({"change": command})
    proposal = assistant_changes.propose(args.change, key, run, NOW, "UTC")
    if completed:
        assistant_storage.capture(run, "", {}, [], "completed")
    return proposal


def confirm(client, proposal):
    response = client.post(f"/assistant/planning-proposals/{proposal['proposal_id']}/confirm")
    assert response.status_code == 200, response.text
    return response.json()


def connect(db):
    db.add(GoogleCalendarConnection(id=1, credentials="test-token", data={
        "account": "me", "selected": ["primary"], "calendars": [{"id": "primary", "name": "Primary"}],
    }))
    db.flush()


def test_commit_plan_reviews_every_ready_task_and_confirms_atomically(client):
    with Session(get_engine()) as db:
        writing = TaskType(name="writing")
        db.add(writing)
        db.flush()
        first = Task(title="Draft", ready_to_plan=True, task_type_id=writing.id)
        second = Task(title="Review", ready_to_plan=True)
        db.add_all([first, second])
        db.commit()
        first_id, second_id = first.id, second.id
    placements = [
        dict(date=DAY, task_id=first_id, start_minute=540, end_minute=600),
        dict(date={"kind": "day_offset", "days": 2}, task_id=second_id, start_minute=600, end_minute=630),
    ]
    command = dict(action="commit_plan", placements=placements)
    draft = stage(command, completed=False)
    assert draft["title"] == "Schedule 2 Tasks"
    assert "Draft" in draft["details"][0] and "writing" in draft["details"][0]
    assert "Review" in draft["details"][1] and "unspecified" in draft["details"][1]
    assert confirm(client, draft)["status"] == "draft"
    with Session(get_engine()) as db:
        assert db.scalar(select(Day)) is None
        assert db.scalar(select(TaskType).where(TaskType.name == "unspecified")) is None
        db.get(Task, second_id).ready_to_plan = False
        db.commit()
    assistant_storage.capture(draft["originating_run_id"], "", {}, [], "completed")
    assert confirm(client, draft)["status"] == "stale"
    with Session(get_engine()) as db:
        assert db.scalar(select(TimeBlock)) is None
        assert db.get(Task, first_id).ready_to_plan
        db.get(Task, second_id).ready_to_plan = True
        db.commit()
    with pytest.raises(ValueError, match="overlap"):
        stage(dict(action="commit_plan", placements=[
            placements[0], placements[1] | {"date": DAY, "start_minute": 570},
        ]))
    proposal = stage(command)
    outcome = confirm(client, proposal)
    assert outcome["status"] == "applied"
    assert confirm(client, proposal) == outcome
    entry, = client.get("/change-history").json()["items"]
    assert entry["source"] == "assistant" and not entry["needs_review"]
    assert "Draft" in str(entry) and "Review" in str(entry)
    with Session(get_engine()) as db:
        blocks = db.scalars(select(TimeBlock).order_by(TimeBlock.id)).all()
        assert [(b.task_id, b.day.date, b.task_type.name) for b in blocks] == [
            (first_id, NOW.date() + dt.timedelta(days=1), "writing"),
            (second_id, NOW.date() + dt.timedelta(days=2), "unspecified"),
        ]
        assert not any(b.task.ready_to_plan for b in blocks)
        category = TaskType(name="reading")
        db.add(category)
        db.commit()
        block_id, type_id = blocks[0].id, category.id
    edit = stage(dict(action="edit_planned_block", block_id=block_id, task_type_id=type_id))
    assert "New Task Type · reading" in edit["details"]
    assert confirm(client, edit)["status"] == "applied"
    with Session(get_engine()) as db:
        assert db.get(TimeBlock, block_id).task_type_id == type_id
        assert db.get(Task, first_id).task_type.name == "writing"


def test_planned_lifecycle_uses_existing_validation_privacy_and_ready_to_plan(client):
    with Session(get_engine()) as db:
        category = TaskType(name="writing")
        db.add(category)
        db.flush()
        task = Task(title="Write report", ready_to_plan=True, task_type_id=category.id)
        db.add(task)
        db.commit()
        tid = task.id
    proposal = stage(dict(action="create_planned_block", date=DAY, start_minute=605, end_minute=625,
                          task_id=tid, note="Initial supporting text"), completed=False)
    assert "The Task will leave Ready to Plan." in proposal["details"]
    assert confirm(client, proposal)["status"] == "draft"
    with Session(get_engine()) as db:
        assert db.get(Task, tid).ready_to_plan
        assert db.scalar(select(Day)) is None
    assistant_storage.capture(proposal["originating_run_id"], "", {}, [], "completed")
    result = confirm(client, proposal)
    assert result["status"] == "applied"
    assert confirm(client, proposal) == result
    with Session(get_engine()) as db:
        block = db.scalars(select(TimeBlock)).one()
        block_id = block.id
        assert block.task_type.name == "writing" and not db.get(Task, tid).ready_to_plan
        assert block.day.date == NOW.date() + dt.timedelta(days=1)
    with pytest.raises(ValueError, match="overlaps"):
        stage(dict(action="create_planned_block", date=DAY, start_minute=610, end_minute=630))
    edit = stage(dict(action="edit_planned_block", block_id=block_id, end_minute=635, name="Outline",
                      task_id=None, note="Second note"))
    assert "Initial supporting text" not in str(edit)
    assert "Replace Supporting Note · Second note" in edit["details"]
    assert confirm(client, edit)["status"] == "applied"
    move = stage(dict(action="move_planned_block", block_id=block_id, start_minute=715))
    assert confirm(client, move)["status"] == "applied"
    with Session(get_engine()) as db:
        block = db.get(TimeBlock, block_id)
        assert (block.start_minute, block.end_minute, block.name, block.task_id, block.note) == (715, 745, "Outline", None, "Second note")
        assert block.task_type.name == "writing"
    append = stage(dict(action="edit_planned_block", block_id=block_id, append_note="Follow-up"))
    assert "Second note" not in str(append)
    assert confirm(client, append)["status"] == "applied"
    assert confirm(client, stage(dict(action="edit_planned_block", block_id=block_id, task_id=tid)))["status"] == "applied"
    with Session(get_engine()) as db:
        block = db.get(TimeBlock, block_id)
        assert block.task_id == tid and block.note == "Second note\nFollow-up"
    assert confirm(client, stage(dict(action="delete_planned_block", block_id=block_id)))["status"] == "applied"
    with Session(get_engine()) as db:
        assert db.scalar(select(TimeBlock)) is None and db.get(Task, tid) is not None


def test_exact_whole_move_keeps_seconds_and_cross_midnight_duration(client):
    a = NOW + dt.timedelta(days=1, hours=23, minutes=23, seconds=42)
    with Session(get_engine()) as db:
        task_type = TaskType(name="work")
        db.add(task_type)
        db.flush()
        row = TimeBlock(lane=BlockLane.planned, task_type_id=task_type.id, note="Keep")
        plans.set_interval(db, row, a, a + dt.timedelta(minutes=93), "UTC")
        db.commit()
        block_id = row.id
    move = stage(dict(action="move_planned_block", block_id=block_id, date={"kind": "day_offset", "days": 2}))
    assert confirm(client, move)["status"] == "applied"
    with Session(get_engine()) as db:
        block = db.get(TimeBlock, block_id)
        assert plans.interval(block, "UTC") == (a + dt.timedelta(days=1), a + dt.timedelta(days=1, minutes=93))
        assert block.note == "Keep"


def test_project_and_task_type_branch_recheck_and_deletion(client):
    assert confirm(client, stage(dict(action="create_project", name=" Outing ")))["status"] == "applied"
    with Session(get_engine()) as db:
        project_id = db.scalars(select(Project)).one().id
    assert confirm(client, stage(dict(action="rename_project", project_id=project_id, name="Trip")))["status"] == "applied"
    project_delete = stage(dict(action="delete_project", project_id=project_id))
    with Session(get_engine()) as db:
        db.add(Task(title="Book transport", project_id=project_id))
        db.commit()
    assert confirm(client, project_delete)["status"] == "stale"
    assert confirm(client, stage(dict(action="delete_project", project_id=project_id)))["status"] == "applied"
    with Session(get_engine()) as db:
        assert db.scalar(select(Project)) is None and db.scalar(select(Task)) is None

    for path in ("  Work // Writing / Reports  ", "Activities", "Ideas/Reports", "Ideas/Drafts"):
        assert confirm(client, stage(dict(action="create_task_type", path=path)))["status"] == "applied"
    with Session(get_engine()) as db:
        writing_id = db.scalar(select(TaskType.id).where(TaskType.name == "work/writing"))
        ideas_id = db.scalar(select(TaskType.id).where(TaskType.name == "ideas"))
        report_id = db.scalar(select(TaskType.id).where(TaskType.name == "work/writing/reports"))
    rename = stage(dict(action="rename_task_type", task_type_id=writing_id, path="activities/writing"))
    assert any("work/writing/reports → activities/writing/reports" in line for line in rename["details"])
    assert confirm(client, rename)["status"] == "applied"
    merge = stage(dict(action="merge_task_types", task_type_id=ideas_id, destination_id=writing_id))
    with Session(get_engine()) as db:
        db.add(Task(title="Inactive work", task_type_id=ideas_id, deleted_at=NOW))
        db.commit()
    assert confirm(client, merge)["status"] == "applied"  # New references follow a reviewed branch merge.
    with Session(get_engine()) as db:
        assert db.get(TaskType, report_id).name == "activities/writing/reports"
        assert db.get(TaskType, ideas_id).merged_into_id == writing_id
        assert db.scalar(select(Task)).task_type_id == writing_id
        drafts_id = db.scalar(select(TaskType.id).where(TaskType.name == "activities/writing/drafts"))
        db.add(Task(title="Another archived task", task_type_id=drafts_id, archived_at=NOW))
        db.commit()
    with pytest.raises(ValueError, match="should become Unset"):
        stage(dict(action="delete_task_type", task_type_id=drafts_id))
    deletion = stage(dict(action="delete_task_type", task_type_id=drafts_id, clear_task_references=True))
    assert "1 archived" in " ".join(deletion["details"])
    assert confirm(client, deletion)["status"] == "applied"
    with Session(get_engine()) as db:
        assert db.scalar(select(Task).where(Task.title == "Another archived task")).task_type_id is None


@pytest.mark.parametrize("change", ["new_goal", "replaced_type"])
def test_assistant_cannot_delete_an_unreviewed_type_or_goal(client, change):
    source = category(client, "notes")
    command = dict(action="delete_task_type", task_type_id=source)
    proposal = stage(command)
    if change == "new_goal":
        added = client.post("/time-goals", json={
            "task_type_id": source, "start_date": "2026-09-21", "target_minutes": 60,
        })
        assert added.status_code == 201, added.text
        with pytest.raises(ValueError, match="Time Goals"):
            stage(command)
    else:
        assert delete_type(client, source).status_code == 204
        category(client, "notes")
    before = client.get("/task-types").json()
    assert confirm(client, proposal)["status"] == "stale"
    assert client.get("/task-types").json() == before


def test_receipt_failure_rolls_back_domain_service_commit(client, monkeypatch):
    proposal = stage(dict(action="create_project", name="Atomic"))
    flush = Session.flush

    def broken_flush(db, *args, **kwargs):
        if any(isinstance(row, AssistantChange) and row.receipt for row in db.dirty):
            raise TimeoutError("receipt save failed")
        return flush(db, *args, **kwargs)

    monkeypatch.setattr(Session, "flush", broken_flush)
    response = client.post(f"/assistant/planning-proposals/{proposal['proposal_id']}/confirm")
    assert response.status_code == 503
    with Session(get_engine()) as db:
        assert db.scalar(select(Project)) is None
    monkeypatch.setattr(Session, "flush", flush)
    assert client.get("/change-history").json()["items"] == []
    assert confirm(client, proposal)["status"] == "applied"


def test_calendar_reads_do_not_materialize_and_hide_private_data(monkeypatch):
    monkeypatch.setattr(assistant_calendar, "utc_now", lambda: NOW)
    with Session(get_engine()) as db:
        assert not assistant_calendar.read_calendar(assistant_calendar.ReadCalendarArgs())["connected"]
        assert db.get(GoogleCalendarConnection, 1) is None
        connect(db)
        sync(db, [event("imported", 9), event("excluded", 11)])
        rows = {r.data["name"]: r for r in db.scalars(select(GoogleCalendarOccurrence))}
        imported = rows["imported"].id
        google_calendar.exclude(db, rows["excluded"], NOW)
        rows["excluded"].note = "Private calendar note"
        db.commit()
    state = assistant_calendar.read_calendar(assistant_calendar.ReadCalendarArgs())
    assert state["connected"] and state["notices"][0]["status"] == "excluded"
    assert "Private calendar note" not in str(state) and "test-token" not in str(state)
    read = read_activity(ReadActivityArgs(when="2030-01-02"))
    block = read["blocks"][0]
    assert block["google_calendar"] == {"occurrence_id": imported, "calendar": "Primary", "frozen": False}


def test_calendar_refresh_and_conflict_recheck(client, monkeypatch):
    monkeypatch.setattr(assistant_changes, "utc_now", lambda: NOW)
    monkeypatch.setattr(assistant_calendar.source, "configured", lambda settings: True)
    with Session(get_engine()) as db:
        connect(db)
        category = TaskType(name="work")
        db.add(category)
        db.flush()
        a = NOW + dt.timedelta(days=1, hours=9)
        block = TimeBlock(lane=BlockLane.planned, task_type_id=category.id, name="Focus")
        plans.set_interval(db, block, a, a + dt.timedelta(hours=1), "UTC")
        sync(db, [event("meeting", 9)])
        row = db.scalars(select(GoogleCalendarOccurrence)).one()
        db.commit()
        occurrence, blocker = row.id, block.id
    syncs = []

    def synchronize(db, settings, now):
        syncs.append(now)
        google_calendar.reconcile(db, now)

    monkeypatch.setattr(google_calendar, "synchronize", synchronize)
    change = dict(action="resolve_calendar_conflict", occurrence_id=occurrence, resolution="make_room",
                  edits=[{"action": "remove", "block_id": blocker}])
    proposal = stage(change)
    assert not syncs
    assert "Remove Focus" in " ".join(proposal["details"])
    assert confirm(client, proposal)["status"] == "applied"
    assert len(syncs) == 1
    with Session(get_engine()) as db:
        assert db.get(TimeBlock, blocker) is None or db.get(TimeBlock, blocker).name != "Focus"
        assert db.get(GoogleCalendarOccurrence, occurrence).data["status"] == "imported"
    refresh = stage(dict(action="refresh_calendar"))
    assert confirm(client, refresh)["status"] == "applied"
    assert confirm(client, refresh)["status"] == "applied"
    assert len(syncs) == 2


def test_calendar_changes_require_a_fresh_review_and_failed_refresh_is_retryable(client, monkeypatch):
    monkeypatch.setattr(assistant_changes, "utc_now", lambda: NOW)
    monkeypatch.setattr(assistant_calendar, "utc_now", lambda: NOW)
    monkeypatch.setattr(assistant_calendar.source, "configured", lambda settings: True)
    with Session(get_engine()) as db:
        connect(db)
        category = TaskType(name="work")
        db.add(category)
        db.flush()
        a = NOW + dt.timedelta(days=1, hours=9)
        block = TimeBlock(lane=BlockLane.planned, task_type_id=category.id, name="Focus")
        plans.set_interval(db, block, a, a + dt.timedelta(hours=1), "UTC")
        sync(db, [event("meeting", 9)])
        row = db.scalars(select(GoogleCalendarOccurrence)).one()
        db.commit()
        occurrence, blocker = row.id, block.id
    proposal = stage(dict(action="resolve_calendar_conflict", occurrence_id=occurrence, resolution="make_room",
                          edits=[{"action": "remove", "block_id": blocker}]))

    def synchronize(db, settings, now):
        sync(db, [event("meeting", 10)], now)

    monkeypatch.setattr(google_calendar, "synchronize", synchronize)
    assert confirm(client, proposal)["status"] == "stale"
    with Session(get_engine()) as db:
        assert db.get(TimeBlock, blocker).name == "Focus"
        imported = db.get(GoogleCalendarOccurrence, occurrence).block_id
    with pytest.raises(ValueError, match="in Google Calendar"):
        stage(dict(action="move_planned_block", block_id=imported, start_minute=1020))
    edit = stage(dict(action="edit_planned_block", block_id=imported, note="Meeting context"))
    assert confirm(client, edit)["status"] == "applied"
    deletion = stage(dict(action="delete_planned_block", block_id=imported))
    assert deletion["confirm_label"] == "Leave out meeting"
    assert confirm(client, deletion)["status"] == "applied"

    def failed(db, settings, now):
        sync(db, [event("meeting", 11)], now)
        raise assistant_calendar.source.GoogleUnavailable("Test outage")

    monkeypatch.setattr(google_calendar, "synchronize", failed)
    refresh = stage(dict(action="refresh_calendar"))
    assert confirm(client, refresh)["status"] == "pending"
    state = assistant_calendar.read_calendar(assistant_calendar.ReadCalendarArgs())
    assert state["sync_failed"] and state["notices"][0]["status"] == "excluded"
    assert state["notices"][0]["start"] == "2030-01-02T10:00:00+00:00"
    monkeypatch.setattr(google_calendar, "synchronize", synchronize)
    assert confirm(client, refresh)["status"] == "applied"


def test_planning_proposal_stream_is_capability_gated_and_saved(client, monkeypatch):
    async def fake(messages, snapshots, **kwargs):
        model = scripted(call(assistant_changes.TOOL_NAME, {"change": {"action": "create_project", "name": "Launch"}}), answer())
        async for item in translate_events(build_agent(model).astream_events({"messages": messages}, version="v2"), snapshots):
            yield item

    monkeypatch.setattr(assistant, "agent_events", fake)
    for capabilities in ([], [CAPABILITY]):
        created = client.post("/assistant/conversations", json={"capabilities": capabilities}).json()
        assert created["capabilities"] == capabilities
        events = decode(client.post(f"/assistant/conversations/{created['conversation_id']}/messages",
                                    json={"message": "Create Project Launch", "run_id": str(uuid4())}))
        proposals = [event for kind, event in events if kind == "planning_proposal"]
        assert events[-1][0] == "completed"
        if capabilities:
            assert confirm(client, proposals[0])["status"] == "applied"
        else:
            assert proposals == []


def test_calendar_read_is_retained_with_its_own_tool_identity(client, monkeypatch):
    async def fake(messages, snapshots, **kwargs):
        model = scripted(call("read_google_calendar", {}), answer())
        async for item in translate_events(build_agent(model).astream_events({"messages": messages}, version="v2"), snapshots):
            yield item

    monkeypatch.setattr(assistant, "agent_events", fake)
    key = client.post("/assistant/conversations").json()["conversation_id"]
    run = str(uuid4())
    assert decode(client.post(f"/assistant/conversations/{key}/messages",
                              json={"message": "Did Google Calendar sync?", "run_id": run}))[-1][0] == "completed"
    assert client.post(f"/assistant/conversations/{key}/runs/{run}/ack").status_code == 204
    _, messages, snapshots = assistant_storage.load(key)
    saved = next(iter(snapshots.values()))
    assert saved["schema_version"] == 5 and not saved["connected"]
    assert messages[1].tool_calls[0]["name"] == "read_google_calendar"


def test_planning_migration_on_legacy_database(tmp_path, prepare_legacy_schema):
    engine = _create_engine(f"sqlite:///{tmp_path / 'planning.sqlite'}")
    try:
        prepare_legacy_schema(engine, "046_stream_F_assistant_changes")
        schema = inspect(engine)
        assert set(column["name"] for column in schema.get_columns("assistant_changes")) == {
            "id", "run_id", "proposal", "command", "guard", "receipt",
        }
        assert schema.get_foreign_keys("assistant_changes")[0]["referred_table"] == "assistant_attempts"
    finally:
        engine.dispose()
