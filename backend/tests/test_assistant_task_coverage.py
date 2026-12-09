import datetime as dt
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time import utc_now
from app.db.session import get_engine
from app.models.battle_plan import Project, RecurrenceOccurrence, RecurringTemplate, Task, TaskStatus
from app.models.time_block import TimeBlock
from app.services import assistant_storage
from app.services import assistant_task_operations as ops
from app.services.assistant_tasks import ReadTasksArgs, read_tasks
from tests.test_assistant_task_operations import confirm, draft, patch, task


def read(**arguments):
    key = str(uuid4())
    assistant_storage.create(key, [])
    return read_tasks(ReadTasksArgs.model_validate(arguments), key)


def routine(client, **fields):
    values = {"title": "Routine", "mode": "scheduled", "frequency": "daily", "start_date": utc_now().date().isoformat()}
    response = client.post("/recurring-templates", json=values | fields)
    assert response.status_code == 201, response.text
    return response.json()


def action(op, task_id):
    return {"op": op, "target": {"id": task_id}}


def series_action(op, series_id, **fields):
    return {"op": op, "series_id": series_id, **fields}


def undo(proposal, receipt, submission_id=None):
    return ops.undo(proposal["operation_id"], receipt["undo"]["undo_operation_id"], submission_id or str(uuid4()))


def test_series_read_matches_rules_and_projects_without_writes(client):
    start = utc_now().date() + dt.timedelta(days=21)
    row = routine(client, start_date=start.isoformat(), cycle_limit=4, checklist_titles=["Open workbook"],
                  preplanning_schedule={"slots": [{"start_minute": 540, "end_minute": 600}]})
    with Session(get_engine()) as db:
        db.add(RecurrenceOccurrence(template_id=row["id"], occurrence_key=f"scheduled:{start}",
                                   cycle_start=start, cycle_end=start, suppressed=True))
        db.commit()
    arguments = {"mode": "series", "series_ids": [row["id"], 111], "upcoming": {
        "start": start.isoformat(), "end": (start + dt.timedelta(days=10)).isoformat()}}
    result = read(**arguments)
    assert result["kind"] == "series"
    series, missing = result["rows"]
    assert series["cycle_limit"] == 4 and series["frequency"] == "daily"
    assert series["checklist_items"][0]["title"] == "Open workbook"
    assert series["preplanning_slots"][0]["start_minute"] == 540
    assert [item["start"] for item in series["upcoming"]] == [(start + dt.timedelta(days=n)).isoformat() for n in (1, 2, 3)]
    assert all(item["saved_task_id"] is None for item in series["upcoming"])
    assert missing == {"id": 111, "kind": "recurring_series", "availability": "unavailable"}
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(Task)) == 0
        assert db.scalar(select(func.count()).select_from(TimeBlock)) == 0
        assert db.scalar(select(func.count()).select_from(RecurrenceOccurrence)) == 1
    quota = routine(client, title="Training", mode="quota", frequency="weekly", quota_count=2, start_date=start.isoformat())
    projected = read(mode="series", series_ids=[quota["id"]], upcoming=arguments["upcoming"])["rows"][0]
    assert projected["quota_count"] == 2
    assert {item["kind"] for item in projected["upcoming"]} == {"quota_period"}
    assert all(item["saved_task_id"] is None for item in projected["upcoming"])


def test_saved_recurring_completion_quota_and_recoverable_batch_undo(client):
    scheduled = routine(client)
    quota = routine(client, title="Training", mode="quota", frequency="weekly", quota_count=2)
    with Session(get_engine()) as db:
        occurrence_id = db.scalar(select(Task.id).where(Task.recurring_template_id == scheduled["id"],
                                  Task.recurrence_kind == "scheduled").order_by(Task.id))
        sessions = list(db.scalars(select(Task.id).where(Task.recurring_template_id == quota["id"],
                            Task.recurrence_kind == "quota_session").order_by(Task.id).limit(2)))
        tracker_id = db.get(Task, sessions[0]).parent_id
    ids = [occurrence_id, *sessions]
    proposal = draft([action("complete_now", target) for target in ids])
    assert [target["kind"] for target in proposal["review_targets"]] == ["occurrence", "session", "session"]
    assert proposal["side_effects"][str(sessions[1])]["quota_progress"] == {"required": 2, "before": 1, "after": 2}
    code, result = confirm(proposal)
    assert code == 200, result
    with Session(get_engine()) as db:
        assert all(db.get(Task, target).status == TaskStatus.completed for target in [*ids, tracker_id])
    submission = str(uuid4())
    code, undone = undo(proposal, result["receipt"], submission)
    assert code == 200, undone
    assert undone["receipt"]["target_ids"] == sorted(ids)
    assert undo(proposal, result["receipt"], submission)[1]["receipt"] == undone["receipt"]
    with Session(get_engine()) as db:
        assert all(db.get(Task, target).status == TaskStatus.open for target in [*ids, tracker_id])
    with pytest.raises(ValueError, match="completable"):
        draft([action("complete_now", tracker_id)])
    assert confirm(draft([action("complete_now", sessions[0])]))[0] == 200
    reopening = draft([action("reopen_task", sessions[0])])
    assert reopening["side_effects"][str(sessions[0])]["quota_progress"]["after"] == 0
    code, result = confirm(reopening)
    assert code == 200, result
    assert undo(reopening, result["receipt"])[0] == 200
    with Session(get_engine()) as db:
        assert db.get(Task, sessions[0]).status == TaskStatus.completed
        assert db.get(Task, tracker_id).status == TaskStatus.in_progress


def test_skipped_occurrence_requires_completion_within_its_period(client):
    date = utc_now().date() - dt.timedelta(days=2)
    row = routine(client, start_date=date.isoformat(), confirm_backfill=True)
    with Session(get_engine()) as db:
        task_id = db.scalar(select(RecurrenceOccurrence.task_id).where(
            RecurrenceOccurrence.template_id == row["id"], RecurrenceOccurrence.cycle_start == date))
    with pytest.raises(ValueError, match="within the Skipped"):
        draft([action("complete_now", task_id)])
    earlier = action("complete_at", task_id) | {"when": {"kind": "absolute", "date": date.isoformat()}}
    code, result = confirm(draft([earlier]))
    assert code == 200, result
    assert result["receipt"]["effects"]["completion_instants"][0]["local_date"] == date.isoformat()


def test_saved_occurrence_edit_and_subtask_undo_restore_overrides(client):
    series = routine(client, checklist_titles=["Original item"])
    with Session(get_engine()) as db:
        root = db.scalar(select(Task).where(Task.recurring_template_id == series["id"],
                         Task.recurrence_kind == "scheduled").order_by(Task.id))
        root_id, child_id = root.id, root.subtasks[0].id
        original_title, original_description, original_overrides = root.title, root.description, root.recurrence_overrides_json
        child_overrides = root.subtasks[0].recurrence_overrides_json
    with pytest.raises(ValueError, match="cannot belong to a Project"):
        draft([patch(root_id, project_id=10)])
    with pytest.raises(ValueError, match="changes its series"):
        draft([action("set_task_position", root_id) | {"position": 3}])
    parent = {"id": root_id}
    proposal = draft([patch(root_id, title="One instance", description="Private replacement", status="in_progress"),
        {"op": "rename_subtask", "parent_id": root_id, "subtask_id": child_id, "title": "Renamed instance item"},
        {"op": "set_subtask_checked", "parent": parent, "target": {"id": child_id}, "checked": True},
        {"op": "add_subtask", "parent": parent, "ref": "local", "title": "Local item"}])
    assert "Private replacement" not in str(proposal)
    code, result = confirm(proposal)
    assert code == 200, result
    local_id = result["receipt"]["created"]["local"]
    with Session(get_engine()) as db:
        root, child, local = [db.get(Task, i) for i in (root_id, child_id, local_id)]
        assert (root.title, root.status) == ("One instance", TaskStatus.in_progress)
        assert (child.title, child.checked) == ("Renamed instance item", True)
        assert child.checklist_item_id and local.checklist_item_id is None
        assert root.occurrence.structurally_protected
        assert root.recurrence_overrides_json != original_overrides
    assert undo(proposal, result["receipt"])[0] == 200
    with Session(get_engine()) as db:
        root, child, local = [db.get(Task, i) for i in (root_id, child_id, local_id)]
        assert (root.title, root.description, root.status) == (original_title, original_description, TaskStatus.open)
        assert root.recurrence_overrides_json == original_overrides
        assert (child.title, child.checked, child.recurrence_overrides_json) == ("Original item", False, child_overrides)
        assert local.deleted_at and root.occurrence.structurally_protected

    removed = draft([{"op": "remove_subtask", "parent_id": root_id, "subtask_id": child_id}])
    code, result = confirm(removed)
    assert code == 200, result
    assert undo(removed, result["receipt"])[0] == 200


def test_occurrence_lifecycle_and_session_edit_follow_saved_task_rules(client):
    scheduled = routine(client, checklist_titles=["First item"])
    quota = routine(client, title="Quota", mode="quota", frequency="daily", quota_count=2)
    with Session(get_engine()) as db:
        occurrence = db.scalar(select(Task).where(Task.recurring_template_id == scheduled["id"],
                             Task.recurrence_kind == "scheduled").order_by(Task.id))
        root_id, child_id = occurrence.id, occurrence.subtasks[0].id
        session = db.scalar(select(Task).where(Task.recurring_template_id == quota["id"],
                          Task.recurrence_kind == "quota_session").order_by(Task.id))
        session_id, tracker_id = session.id, session.parent_id
    trash = draft([action("trash_task", root_id)])
    assert trash["side_effects"][str(root_id)]["affected_subtask_ids"] == [child_id]
    code, result = confirm(trash)
    assert code == 200, result
    assert read(mode="search", state="trash")["rows"][0]["id"] == root_id
    assert confirm(draft([action("restore_task", root_id)]))[0] == 200
    for kind in ("complete_now", "archive_task", "unarchive_task"):
        assert confirm(draft([action(kind, root_id)]))[0] == 200

    p = draft([patch(session_id, title="Named session", status="in_progress")])
    target, = p["review_targets"]
    assert target["kind"] == "session" and target["after"]["quota_tracker_status"] == "in_progress"
    code, result = confirm(p)
    assert code == 200, result
    with Session(get_engine()) as db:
        assert db.get(Task, session_id).title == "Named session"
        assert db.get(Task, tracker_id).status == TaskStatus.in_progress
    assert undo(p, result["receipt"])[0] == 200
    with Session(get_engine()) as db:
        assert db.get(Task, tracker_id).status == TaskStatus.open
    with pytest.raises(ValueError, match="Quota Tracker"):
        draft([patch(tracker_id, status="in_progress")])


def test_lifecycle_reads_and_undo_use_current_children():
    root = task(status=TaskStatus.completed, completed_at=utc_now())
    child = task(parent_id=root)
    p = draft([action("archive_task", root)])
    assert p["side_effects"][str(root)] == {"affected_subtask_ids": [child]}
    other = task(parent_id=root)
    assert confirm(p)[1]["status"] == "stale"
    p = ops.refresh_proposal(p["proposal_id"])
    code, result = confirm(p)
    assert code == 200, result
    rows = read(mode="search", state="archived")["rows"]
    assert [row["id"] for row in rows] == [root]
    assert {r["id"] for r in rows[0]["subtasks"]} == {child, other}
    assert undo(p, result["receipt"])[0] == 200
    with Session(get_engine()) as db:
        assert all(db.get(Task, i).archived_at is None for i in (root, child, other))
    for op in ["archive_task", "unarchive_task", "trash_task"]:
        assert confirm(draft([action(op, root)]))[0] == 200
    stale_trash = task(deleted_at=utc_now() - dt.timedelta(days=31))
    rows = read(mode="search", state="trash")["rows"]
    assert [row["id"] for row in rows] == [root]
    with pytest.raises(ValueError, match="retention"):
        draft([action("restore_task", stale_trash)])
    assert confirm(draft([action("restore_task", root)]))[0] == 200
    with pytest.raises(ValueError, match="already in Trash"):
        draft([action("delete_task", root)])
    assert confirm(draft([action("trash_task", root)]))[0] == 200
    code, result = confirm(draft([action("delete_task", root)]))
    assert code == 200 and "undo" not in result["receipt"]
    with Session(get_engine()) as db:
        assert not any(db.get(Task, i) for i in (root, child, other))
        assert db.get(Task, stale_trash) is not None


def test_move_order_remove_and_undo_are_atomic():
    with Session(get_engine()) as db:
        project = Project(name="Research")
        db.add(project)
        db.commit()
        project_id = project.id
    source, destination = task(), task(project_id=project_id)
    child, remove = task(parent_id=source, checked=True), task(parent_id=source)
    subtask_fields = {"subtask_id": child, "parent_id": source, "destination_parent_id": destination, "position": 7}
    p = draft([{"op": "move_subtask", **subtask_fields}, {"op": "remove_subtask", "subtask_id": remove, "parent_id": source},
               {**action("set_task_position", destination), "position": 9}])
    code, result = confirm(p)
    assert code == 200, result
    with Session(get_engine()) as db:
        moved = db.get(Task, child)
        assert (moved.parent_id, moved.project_id, moved.position, moved.checked) == (destination, project_id, 7, True)
        assert db.get(Task, remove).deleted_at and db.get(Task, destination).position == 9
    assert undo(p, result["receipt"])[0] == 200
    with Session(get_engine()) as db:
        moved = db.get(Task, child)
        assert (moved.parent_id, moved.project_id, moved.position, moved.checked) == (source, None, 0, True)
        assert db.get(Task, remove).deleted_at is None and db.get(Task, destination).position == 0


def test_undo_large_description_is_private_and_conflict_checked():
    old = "Private old text " * 10000
    task_id = task(description=old)
    p = draft([patch(task_id, description="Private new text", ready_to_plan=True)])
    assert p["review_targets"][0]["before"]["description"]["characters"] == len(old)
    full = ops.review(p["proposal_id"])
    assert full["review_targets"][0]["after"]["description"] == "Private new text"
    code, result = confirm(p)
    assert code == 200, result
    assert "Private" not in str(result)
    assert undo(p, result["receipt"])[0] == 200
    with Session(get_engine()) as db:
        assert db.get(Task, task_id).description == old and not db.get(Task, task_id).ready_to_plan
    p = draft([patch(task_id, title="New title")])
    code, result = confirm(p)
    assert code == 200, result
    with Session(get_engine()) as db:
        db.get(Task, task_id).title = "Newer title"
        db.commit()
    code, result = undo(p, result["receipt"])
    assert code == 409 and result["submission"]["reason"] == "undo_conflict"


def test_undo_creation_moves_only_the_created_work_to_trash():
    parent = task()
    existing = task(parent_id=parent)
    proposal = draft([{"op": "add_subtask", "ref": "new", "parent": {"id": parent}, "title": "Check that"}])
    code, result = confirm(proposal)
    assert code == 200, result
    created = result["receipt"]["created"]["new"]
    assert undo(proposal, result["receipt"])[0] == 200
    with Session(get_engine()) as db:
        assert db.get(Task, created).deleted_at is not None
        assert db.get(Task, parent).deleted_at is None and db.get(Task, existing).deleted_at is None


def test_series_pause_removes_only_reviewed_generated_work_and_preserves_history(client):
    row = routine(client, checklist_titles=["Read"], preplanning_schedule={"slots": [{"start_minute": 540, "end_minute": 600}]})
    p = draft([series_action("pause_series", row["id"])])
    effect = p["side_effects"][f'series:{row["id"]}']
    assert effect["removed_plan_count"] > 0 and effect["removed_occurrences"]
    code, result = confirm(p)
    assert code == 200, result
    assert result["receipt"]["effects"]["removed_occurrence_ids"] == [r["task_id"] for r in effect["removed_occurrences"]]
    assert "undo" not in result["receipt"]
    with Session(get_engine()) as db:
        assert db.get(RecurringTemplate, row["id"]).status.value == "paused"
        assert db.scalar(select(func.count()).select_from(TimeBlock)) == 0
    p = draft([series_action("patch_series", row["id"], set={"interval": 2, "checklist_titles": ["Read and review"],
                            "preplanning_schedule": {"slots": [{"start_minute": 600, "end_minute": 660}]}})])
    assert p["review_targets"][0]["after"]["checklist_titles"] == ["Read and review"]
    assert confirm(p)[0] == 200
    current = read(mode="series", series_ids=[row["id"]])["rows"][0]
    assert current["interval"] == 2 and current["preplanning_slots"][0]["start_minute"] == 600
    assert current["checklist_items"][0]["title"] == "Read and review"
    assert confirm(draft([series_action("end_series", row["id"])]))[0] == 200
    assert read(mode="series", series_ids=[row["id"]])["rows"][0]["status"] == "ended"


def test_active_series_checklist_rebuilds_only_unprotected_occurrences(client):
    row = routine(client, checklist_titles=["First", "Second"])
    series_id = row["id"]
    with Session(get_engine()) as db:
        occurrences = list(db.scalars(select(RecurrenceOccurrence).where(
            RecurrenceOccurrence.template_id == series_id).order_by(RecurrenceOccurrence.cycle_start)))
        protected_id, pristine_id = occurrences[0].task_id, occurrences[1].task_id
        occurrences[0].structurally_protected = True
        db.commit()
    with pytest.raises(ValueError, match="current generation window"):
        draft([series_action("patch_series", series_id, set={"interval": 2})])
    p = draft([series_action("patch_series", series_id, set={"checklist_titles": ["Renamed"]})])
    effect = p["side_effects"][f"series:{series_id}"]
    assert effect["unlinked_checklist_items"][0]["linked_subtask_count"] > 0
    ids = {item["task_id"] for item in effect["rebuild_checklist_occurrences"]}
    assert pristine_id in ids and protected_id not in ids
    code, result = confirm(p)
    assert code == 200, result
    with Session(get_engine()) as db:
        protected = db.get(Task, protected_id)
        pristine = db.get(Task, pristine_id)
        assert {child.title for child in protected.subtasks} == {"First", "Second"}
        assert [child.title for child in pristine.subtasks] == ["Renamed"]
