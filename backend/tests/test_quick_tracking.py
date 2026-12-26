import asyncio
import datetime as dt
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.activity import ActivityOperation
from app.models.assistant import AssistantTrackingReview
from app.models.battle_plan import Task
from app.models.task_type import TaskType
from app.schemas.activity import ActivityCommand
from app.services import activity_service, assistant_agent, assistant_reviews
from app.services import quick_tracking as quick
from tests.test_assistant_domain import tool_call
from tests.test_assistant_tracking import scripted


def interpreted(monkeypatch, action="track", minutes=10, task_type="Work", request_id=None,
                message="Track work", duration=None, reference_at=None):
    async def workflow(state, message, now):
        start = now - dt.timedelta(minutes=minutes)
        return quick.language.Decision(action=action, task_type=task_type if action == "track" else None), {}, {
            "timing": "extract", "effective_at": start.isoformat(),
            "effective_end": (start + duration).isoformat() if duration else None}
    monkeypatch.setattr(quick.language, "interpret_specialist", workflow)
    with Session(get_engine()) as db:
        if not db.scalar(select(TaskType)):
            db.add_all([TaskType(name="Work"), TaskType(name="Meals")]); db.commit()
    return asyncio.run(quick.interpret(quick.QuickRequest(
        request_id=request_id or uuid4(), message=message, source="tile", reference_at=reference_at)))


def execute(result, kind, sequence, target_source=None):
    with Session(get_engine()) as db:
        snapshot = activity_service.read(db, "UTC")
        now = dt.datetime.now(dt.UTC)
        body = ActivityCommand(operation_id=result["request_id"], quick_tracking_id=result["request_id"],
            device_id="quick-test", sequence=sequence, action_at=now, calibration={"server_at": now, "offset_ms": 0},
            base_cursor=snapshot.cursor, target_id=snapshot.current.id if snapshot.current and kind != "add" else None,
            kind=kind, task_type_id=result["task_type_id"], selection_snapshot=True,
            name=result.get("block_name"), task_id=result.get("task_id"),
            target_source=target_source, target_start_at=snapshot.current.start_at if target_source else None,
            effective={"mode": "range" if kind in {"edit", "add"} else "instant",
                       "at": result["effective_at"], "end": result.get("effective_end")})
        after = activity_service.execute(db, body, "UTC")
        assert activity_service.execute(db, body, "UTC").cursor == after.cursor
        return after, body


def test_interpretation_does_not_mutate_and_retry_returns_same_time(monkeypatch):
    result = interpreted(monkeypatch)
    again = interpreted(monkeypatch, request_id=result["request_id"])
    assert again == result
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(ActivityOperation)) == 0
    after, _ = execute(result, "start", 1)
    assert after.current.task_type.name == "Work"
    assert len(assistant_reviews.listing()["items"]) == 1


def test_voice_route_negotiates_and_replays_without_a_tracking_receipt(client, monkeypatch):
    async def route(state, message, now):
        assert state["allow_assistant"]
        return quick.language.Decision(action=None), {}, {"choice": "internal"}

    monkeypatch.setattr(quick.language, "interpret_specialist", route)
    request = {"request_id": str(uuid4()), "message": "What is on my plan tomorrow?", "source": "assistant"}
    headers = {"X-Timebox-Voice-Assistant": "true"}
    response = client.post("/assistant/quick-tracking", json=request, headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["assistant"] and result["action"] is None and result["effective_at"] is None
    assert client.post("/assistant/quick-tracking", json=request, headers=headers).json() == result
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(ActivityOperation)) == 0
        assert db.scalar(select(func.count()).select_from(AssistantTrackingReview)) == 0


@pytest.mark.parametrize("message", ["Open Tasks.", "Open Battle Plan.", "open battle plan", "Open Chronicle!"])
def test_navigation_routes_to_assistant_without_model_or_tracking(client, monkeypatch, message):
    async def unexpected(*args):
        pytest.fail("Explicit navigation started tracking interpretation")

    monkeypatch.setattr(quick.language, "interpret_specialist", unexpected)
    response = client.post("/assistant/quick-tracking", headers={"X-Timebox-Voice-Assistant": "true"},
                           json={"request_id": str(uuid4()), "source": "tile", "message": message})
    assert response.status_code == 200
    result = response.json()
    assert result["assistant"] and result["action"] is None and result["effective_at"] is None
    assert "destination" not in result


@pytest.mark.parametrize("message,expected", [
    ("Track Work blog named Weekly Wrap.", "Weekly Wrap"),
    ("Track work, blog name Weekly Wrap since 2 PM.", "Weekly Wrap"),
    ("Track Work blog called Weekly Wrap at 3 PM.", "Weekly Wrap"),
    ("Track Work on a blog named Weekly Wrap.", None),
    ("Track writing blog named Weekly Wrap.", None),
    ("Track Work for task blog named Weekly Wrap.", None),
    ("I read a blog called Weekly Wrap.", None),
])
def test_block_name_homophone_requires_explicit_resolved_activity(monkeypatch, message, expected):
    result = interpreted(monkeypatch, message=message)
    assert result["block_name"] == expected and result["question"] == message


def test_start_correction_leaves_gap_then_earlier_stop_removes_later_history(monkeypatch):
    first, _ = execute(interpreted(monkeypatch, minutes=30), "start", 1)
    switched, _ = execute(interpreted(monkeypatch, minutes=20, task_type="Meals"), "switch", 2)
    source = switched.provenance[switched.current.id]
    corrected, _ = execute(interpreted(monkeypatch, minutes=10, task_type="Meals"), "edit", 3, source)
    assert corrected.records[0].end_at == switched.records[0].end_at
    assert corrected.current.start_at > corrected.records[0].end_at
    stopped, _ = execute(interpreted(monkeypatch, action="stop", minutes=25), "stop", 4)
    assert stopped.current is None
    assert len(stopped.records) == 1
    assert stopped.records[0].end_at < first.current.start_at + dt.timedelta(minutes=10)
    rows = assistant_reviews.listing()["items"]
    assert len(rows) == 4 and rows[0]["receipt"]["action"] == "stop"


def test_receipt_and_activity_are_one_transaction(monkeypatch):
    result = interpreted(monkeypatch)
    def fail(*args, **kwargs): raise ValueError("receipt failed")
    monkeypatch.setattr(quick, "receipt", fail)
    with pytest.raises(ValueError, match="receipt failed"):
        execute(result, "start", 1)
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(ActivityOperation)) == 0
        assert db.scalar(select(func.count()).select_from(AssistantTrackingReview)) == 0


def test_interpreted_command_rejects_tampering(monkeypatch):
    result = interpreted(monkeypatch)
    result["task_type_id"] += 1
    with pytest.raises(ValueError, match="selection"):
        execute(result, "start", 1)
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(ActivityOperation)) == 0


def test_late_delivery_keeps_own_receipt_when_another_device_supersedes_it(monkeypatch):
    result = interpreted(monkeypatch)
    received = dt.datetime.fromisoformat(result["received_at"])
    with Session(get_engine()) as db:
        meals = db.scalar(select(TaskType).where(TaskType.name == "Meals"))
        activity_service.execute(db, ActivityCommand(operation_id=uuid4(), device_id="other", sequence=1,
            action_at=received + dt.timedelta(seconds=1), calibration={"server_at": received, "offset_ms": 0},
            base_cursor=0, kind="start", task_type_id=meals.id, selection_snapshot=True,
            effective={"mode": "instant", "at": result["effective_at"]}), "UTC")
        after = activity_service.execute(db, ActivityCommand(operation_id=result["request_id"], quick_tracking_id=result["request_id"],
            device_id="late-client", sequence=1, action_at=received, calibration={"server_at": received, "offset_ms": 0},
            base_cursor=0, kind="start", task_type_id=result["task_type_id"], selection_snapshot=True,
            effective={"mode": "instant", "at": result["effective_at"]}), "UTC")
        assert after.current.task_type.name == "Meals"
        assert after.acknowledgement.outcome == "superseded"
    row = assistant_reviews.listing()["items"][0]
    assert row["record"] is None
    assert row["receipt"]["record"]["task_type"]["name"] == "Work"


def test_stop_that_removes_all_activity_is_not_a_start_correction(monkeypatch):
    execute(interpreted(monkeypatch, minutes=20), "start", 1)
    execute(interpreted(monkeypatch, action="stop", minutes=30), "stop", 2)
    row = assistant_reviews.listing()["items"][0]
    assert row["receipt"]["action"] == "stop"
    assert row["record"] is None and not row["correction_available"]
    with pytest.raises(HTTPException):
        assistant_reviews.correct(row["id"], {"operation_id": uuid4(), "revision": row["revision"],
            "effective_at": dt.datetime.now(dt.UTC) - dt.timedelta(minutes=25)})


def test_explicit_block_name_and_active_task_are_bound_to_command(monkeypatch):
    with Session(get_engine()) as db:
        task = Task(title="Write release notes")
        db.add(task)
        db.commit()
        task_id = task.id
    phrase = 'Working on "Write release notes" in a block named "First draft"'
    result = interpreted(monkeypatch, message=phrase)
    assert (result["block_name"], result["task_id"]) == ("First draft", task_id)
    assert result["task"]["title"] == "Write release notes"
    with pytest.raises(ValueError, match="selection"):
        execute({**result, "block_name": "Different Block Name"}, "start", 1)
    with pytest.raises(ValueError, match="selection"):
        execute({**result, "task_id": None}, "start", 1)
    after, _ = execute(result, "start", 1)
    assert (after.current.name, after.current.task_id) == ("First draft", task_id)
    with Session(get_engine()) as db:
        db.add(Task(title="Write release notes"))
        db.commit()
    assert interpreted(monkeypatch, message=phrase)["task_id"] is None
    assert interpreted(monkeypatch, message="Reading the write release notes guide")["task_id"] is None


def undo(command, sequence):
    with Session(get_engine()) as db:
        snapshot = activity_service.read(db, "UTC")
        now = dt.datetime.now(dt.UTC)
        return activity_service.execute(db, ActivityCommand(operation_id=uuid4(),
            device_id=command.device_id, sequence=sequence, action_at=now,
            calibration={"server_at": now, "offset_ms": 0}, base_cursor=snapshot.cursor,
            kind="undo_switch", undo_operation_id=command.operation_id,
            effective={"mode": "instant", "at": now}), "UTC")


def test_earlier_quick_start_extends_the_same_block_and_undo_restores_it(monkeypatch):
    before, _ = execute(interpreted(monkeypatch, minutes=1), "start", 1)
    result = interpreted(monkeypatch, minutes=20, message="Actually, I started twenty minutes ago.")
    after, command = execute(result, "edit", 2, before.provenance[before.current.id])
    assert after.current.id == before.current.id
    assert after.provenance == before.provenance
    assert quick.instant(after.current.start_at) == quick.instant(result["effective_at"])
    reviews = assistant_reviews.listing()["items"]
    assert len(reviews) == 2
    assert all(row["record"]["id"] == before.current.id for row in reviews)
    correction = next(row for row in reviews if row["run_id"] == result["request_id"])
    assert correction["receipt"]["action"] == "correct_start"
    assert undo(command, 3).records == before.records


def test_concurrent_quick_correction_cannot_split_the_same_running_block(monkeypatch):
    before, _ = execute(interpreted(monkeypatch, minutes=1), "start", 1)
    source = before.provenance[before.current.id]
    first, command = execute(interpreted(monkeypatch, minutes=20), "edit", 2, source)
    stale = interpreted(monkeypatch, minutes=10)
    now = dt.datetime.now(dt.UTC)
    request_id = UUID(stale["request_id"])
    competing = command.model_copy(update={
        "device_id": "other", "operation_id": request_id, "quick_tracking_id": request_id, "action_at": now,
        "effective": command.effective.model_copy(update={"at": quick.instant(stale["effective_at"])}),
    })
    with Session(get_engine()) as db:
        after = activity_service.execute(db, competing, "UTC")
    assert after.acknowledgement.outcome == "superseded"
    assert after.records == first.records


def test_earlier_quick_switch_to_another_activity_replaces_the_block(monkeypatch):
    before, _ = execute(interpreted(monkeypatch, minutes=1), "start", 1)
    after, _ = execute(interpreted(monkeypatch, minutes=20, task_type="Meals"), "switch", 2)
    assert after.current.id != before.current.id
    assert after.current.task_type.name == "Meals"


def test_earlier_day_add_and_undo_leave_current_activity_intact(monkeypatch):
    before, _ = execute(interpreted(monkeypatch), "start", 1)
    result = interpreted(monkeypatch, minutes=1440, duration=dt.timedelta(hours=1), task_type="Meals")
    after, command = execute(result, "add", 2)
    assert after.current == before.current
    historical, = [record for record in after.records if record.id != before.current.id]
    assert quick.instant(historical.end_at) == quick.instant(result["effective_end"])
    with pytest.raises(ValueError, match="overlaps"):
        execute(interpreted(monkeypatch, minutes=1439, duration=dt.timedelta(minutes=15)), "add", 3)
    assert undo(command, 3).records == before.records
    receipt = next(item for item in assistant_reviews.listing()["items"] if item["run_id"] == result["request_id"])
    assert quick.instant(receipt["receipt"]["record"]["end_at"]) == quick.instant(historical.end_at)
    assert receipt["record"] is None


@pytest.mark.parametrize("kind", ["edit", "stop", "switch"])
def test_undo_quick_transition_restores_record_and_identity(monkeypatch, kind):
    before, _ = execute(interpreted(monkeypatch, minutes=30), "start", 1)
    result = interpreted(monkeypatch, action="stop" if kind == "stop" else "track", minutes=10,
                         task_type="Meals" if kind == "switch" else "Work")
    _, command = execute(result, kind, 2, before.provenance[before.current.id] if kind == "edit" else None)
    assert undo(command, 3).records == before.records


def test_retry_window_uses_setting_and_keeps_reporting_day_boundary(monkeypatch):
    settings = quick.get_settings()
    monkeypatch.setattr(settings, "quick_tracking_retry_window_minutes", 1)
    received = dt.datetime.now(dt.UTC)
    with pytest.raises(HTTPException, match="command has expired"):
        interpreted(monkeypatch, reference_at=received - dt.timedelta(minutes=2))
    monkeypatch.setattr(settings, "quick_tracking_retry_window_minutes", 1440)
    previous_day = received.replace(hour=23, minute=59, second=59) - dt.timedelta(days=1)
    with pytest.raises(HTTPException, match="earlier day"):
        interpreted(monkeypatch, reference_at=previous_day)
    assert interpreted(monkeypatch)["retry_window_seconds"] == 86400


def test_quick_interpretation_trace_records_specialist_result(monkeypatch):
    exporter = InMemorySpanExporter()
    tracer = TracerProvider()
    tracer.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(quick, "tracer", tracer.get_tracer(quick.__name__))

    model = scripted(tool_call("TrackingDecision", {
        "outcome": "stop", "task_type": None, "question": None, "effective_time": None,
    }))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [model])
    result = asyncio.run(quick.interpret(quick.QuickRequest(request_id=uuid4(), message="Stop tracking", source="app")))
    root, = (span for span in exporter.get_finished_spans() if span.name == "quick_tracking.interpret")
    assert root.attributes["output.value"] == result["action"] == "stop"
    assert result["usage"]["model_calls"] == 1


@pytest.mark.parametrize("switch", [False, True])
def test_quick_change_type_is_a_guarded_edit_with_one_explicit_choice(client, monkeypatch, switch):
    if switch:
        execute(interpreted(monkeypatch, minutes=30, task_type="Meals"), "start", 1)
    result = interpreted(monkeypatch, message='Track work block named "Lunch"')
    before, _ = execute(result, "switch" if switch else "start", 2)
    source = str(result["request_id"])
    url = f"/assistant/quick-tracking/{source}/type"
    meals = next(t.id for t in before.task_types if t.name == "Meals")
    body = {"operation_id": str(uuid4()), "task_type_id": meals, "task_type_name": "Meals"}
    assert client.post(url, json={**body, "task_type_name": "Stale"}).status_code == 409
    assert client.post(url, json={**body, "name": "overwrite"}).status_code == 422
    response = client.post(url, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["receipt"]["record"]["task_type_id"] == result["task_type_id"]
    assert response.json()["record"]["task_type_id"] == meals
    assert client.post(url, json=body).status_code == 200
    assert client.post(url, json={**body, "operation_id": str(uuid4())}).status_code == 409
    assert client.post(url, json={**body, "task_type_name": "Work", "task_type_id": result["task_type_id"]}).status_code == 409
    with Session(get_engine()) as db:
        after = activity_service.read(db, "UTC")
        assert after.cursor == before.cursor + 1
        assert after.current.task_type_id == meals
        assert after.current.id == before.current.id and after.current.name == before.current.name == "Lunch"
        assert after.current.start_at == before.current.start_at and after.current.end_at is None
        assert len(after.records) == len(before.records)
        assert "type_choice" not in db.get(ActivityOperation, source).intent
        assert db.get(ActivityOperation, body["operation_id"]).intent["type_choice"] == {
            "kind": "correction", "source": source, "previous_id": result["task_type_id"], "chosen_id": meals}


def test_quick_type_rejects_replaced_recording(client, monkeypatch):
    first = interpreted(monkeypatch, minutes=20)
    execute(first, "start", 1)
    second = interpreted(monkeypatch, task_type="Meals")
    final, _ = execute(second, "switch", 2)
    response = client.post(f"/assistant/quick-tracking/{first['request_id']}/type", json={
        "operation_id": str(uuid4()), "task_type_id": second["task_type_id"], "task_type_name": "Meals"})
    assert response.status_code == 409
    with Session(get_engine()) as db:
        assert activity_service.read(db, "UTC").cursor == final.cursor


def test_quick_type_change_preserves_link_and_rejects_undo_of_old_selection(client, monkeypatch):
    with Session(get_engine()) as db:
        task = Task(title="Write release notes")
        db.add(task)
        db.commit()
        task_id = task.id
    result = interpreted(monkeypatch, message='Working on "Write release notes" in a block named "Draft"')
    before, command = execute(result, "start", 1)
    choice = next(t for t in before.task_types if t.name == "Meals")
    body = {"operation_id": str(uuid4()), "task_type_id": choice.id, "task_type_name": choice.name}
    reply = client.post(f"/assistant/quick-tracking/{result['request_id']}/type", json=body)
    assert reply.status_code == 200, reply.text
    assert reply.json()["record"]["task_id"] == task_id
    with pytest.raises(ValueError, match="Undo"):
        undo(command, 2)


def test_quick_type_cannot_restore_an_undone_recording(client, monkeypatch):
    result = interpreted(monkeypatch)
    before, command = execute(result, "start", 1)
    undo(command, 2)
    choice = next(t for t in before.task_types if t.name == "Meals")
    response = client.post(f"/assistant/quick-tracking/{result['request_id']}/type", json={
        "operation_id": str(uuid4()), "task_type_id": choice.id, "task_type_name": choice.name})
    assert response.status_code == 409


def test_quick_tracking_rechecks_permissions_at_execution(client, monkeypatch):
    result = interpreted(monkeypatch)
    client.post("/assistant/preferences", json={"mode": "ask", "version": 0}).raise_for_status()
    with pytest.raises(ValueError, match="Assistant settings changed"):
        execute(result, "start", 1)
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(ActivityOperation)) == 0
