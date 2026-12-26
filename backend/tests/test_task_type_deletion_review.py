"""A permanent deletion may remove only the type and goals that were reviewed."""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text, update

from app.db.activity_admission import admission
from app.db.session import get_engine
from app.models.time_goal import TimeGoalTarget
from tests.test_task_type_delete_atomicity import references, snapshot
from tests.test_task_type_merge import category, merge, preview
from tests.test_task_types_api import delete_type, deletion_preview
from tests.test_time_goals import api as api


def add_goal(api, type_id, unit="week"):
    response = api.post("/time-goals", json={
        "task_type_id": type_id, "unit": unit, "start_date": "2026-09-21", "target_minutes": 60,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def approve(api, review, **resolution):
    return api.delete(f"/task-types/{review['task_type']['id']}", params={
        "preview_token": review["preview_token"], **resolution,
    })


@pytest.mark.parametrize("change", ["merge", "add", "replace", "remove", "rename", "target", "end"])
@pytest.mark.parametrize("move", [False, True], ids=["delete", "retarget"])
def test_recheck_before_clearing_any_reference(api, change, move):
    source = references(api)
    destination = category(api, "destination")
    original = add_goal(api, source)
    assert api.patch(f"/time-goals/{original}/target", json={"target_minutes": 75}).status_code == 204
    reviewed = deletion_preview(api, source)
    assert reviewed["task_type"]["time_goal_usage_count"] == 1
    assert reviewed["goal_summaries"] == ["1 h per week from 2026-09-21 · 1 h 15 min per week from 2026-09-28"]
    if change == "merge":
        writing = category(api, "writing")
        add_goal(api, writing, "day")
        assert merge(api, preview(api, writing, source)).status_code == 200
    if change == "add":
        add_goal(api, source, "month")
    if change in ("replace", "remove"):
        assert api.delete(f"/time-goals/{original}").status_code == 204
        if change == "replace":
            copy = add_goal(api, source)
            assert api.patch(f"/time-goals/{copy}/target", json={"target_minutes": 75}).status_code == 204
    if change == "rename":
        assert api.patch(f"/task-types/{source}", json={"name": "new path"}).status_code == 200
        category(api, "work")
    if change == "target":
        # Overwrite an existing period's target without changing the number of goals or targets.
        assert api.patch(f"/time-goals/{original}/target", json={"target_minutes": 90}).status_code == 204
    if change == "end":
        assert api.post(f"/time-goals/{original}/replace", json={
            "task_type_id": destination, "unit": "day", "interval": 1, "target_minutes": 30,
        }).status_code == 200

    resolution = {"migrate_goals_to": destination} if move else {"delete_goals": True}
    before = snapshot()
    for _ in range(2):
        stale = approve(api, reviewed, clear_task_references=True, **resolution)
        assert stale.status_code == 412, stale.text
        assert snapshot() == before
    refreshed = deletion_preview(api, source)
    assert refreshed["preview_token"] != reviewed["preview_token"]
    assert refreshed["task_type"]["time_goal_usage_count"] == len(refreshed["goal_summaries"])
    if change == "replace":
        assert refreshed["goal_summaries"] == reviewed["goal_summaries"]
    if change == "end":
        assert "Ended 2026-09-27" in refreshed["goal_summaries"][0]
    if change == "rename":
        assert refreshed["task_type"]["name"] == "new path"
    assert approve(api, refreshed, clear_task_references=True, **resolution).status_code == 204
    after = snapshot()
    assert all(row.id != source for row in after["task_types"])
    assert all(row.task_type_id is None for row in after["tasks"] + after["recurring_templates"])
    assert all(row.task_type_id == destination for row in after["time_goals"])
    if move:
        assert after["time_goal_targets"] == before["time_goal_targets"]
    elif change != "end":
        assert after["time_goal_targets"] == []


def test_no_unguarded_or_cross_type_deletion(api):
    notes = category(api, "notes")
    writing = category(api, "writing")
    add_goal(api, notes)
    token = deletion_preview(api, writing)["preview_token"]
    before = snapshot()
    for params in [{}, {"preview_token": ""}, {"preview_token": token}]:
        assert api.delete(f"/task-types/{notes}", params={"delete_goals": True, **params}).status_code == 412
    assert api.delete(f"/task-types/{writing}").status_code == 412
    assert snapshot() == before


def test_approval_cannot_follow_merged_source_or_delete_reused_path(api):
    source, survivor = category(api, "notes"), category(api, "writing")
    add_goal(api, source)
    reviewed = deletion_preview(api, source)
    assert merge(api, preview(api, source, survivor)).status_code == 200
    assert api.patch(f"/task-types/{survivor}", json={"name": "notes"}).status_code == 200
    before = snapshot()
    assert approve(api, reviewed, delete_goals=True).status_code == 404
    assert api.get(f"/task-types/{source}/delete-preview").status_code == 404
    assert snapshot() == before


def test_unused_type_with_reused_id_and_name_is_a_new_identity(api):
    source = category(api, "notes")
    reviewed = deletion_preview(api, source)
    assert delete_type(api, source).status_code == 204
    replacement = category(api, "notes")
    before = snapshot()
    # SQLite can immediately reuse this integer ID. PostgreSQL normally won't.
    assert approve(api, reviewed).status_code == (412 if replacement == source else 404)
    assert snapshot() == before


def test_unrelated_changes_do_not_expire_a_review(api):
    source, other = category(api, "notes"), category(api, "writing")
    add_goal(api, source)
    other_goal = add_goal(api, other)
    reviewed = deletion_preview(api, source)
    assert api.patch(f"/time-goals/{other_goal}/target", json={"target_minutes": 45}).status_code == 204
    assert api.patch(f"/task-types/{other}", json={"name": "reviews"}).status_code == 200
    assert deletion_preview(api, source) == reviewed
    assert approve(api, reviewed, delete_goals=True).status_code == 204
    remaining, = api.get("/time-goals").json()["goals"]
    assert remaining["id"] == other_goal and remaining["next_target_minutes"] == 45


def test_postgres_deletion_waits_for_a_pending_target_edit_before_rechecking(api):
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL request admission")
    source = category(api, "notes")
    goal = add_goal(api, source)
    reviewed = deletion_preview(api, source)
    with ThreadPoolExecutor(1) as pool:
        with admission(engine) as writer:
            writer.execute(update(TimeGoalTarget).where(TimeGoalTarget.goal_id == goal).values(minutes=90))
            deletion = pool.submit(approve, api, reviewed, delete_goals=True)
            # Wait for the DELETE request to queue behind our writer. A row
            # lock when cascading the deletion would already be too late.
            waiting = text("""
                SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory'
                               AND NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))
            """)
            deadline = time.monotonic() + 5
            while not writer.scalar(waiting):
                assert not deletion.done() and time.monotonic() < deadline
                time.sleep(0.01)
            writer.commit()
        assert deletion.result(timeout=10).status_code == 412
    assert deletion_preview(api, source)["goal_summaries"] == ["1 h 30 min per week from 2026-09-21"]
