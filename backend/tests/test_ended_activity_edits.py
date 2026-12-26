"""The web editor checks the recording the person saw, even on delayed delivery."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.db.session import get_engine
from tests.test_activity_planning import setup_plan
from tests.test_activity_reconciliation import at, correction, make, send, tracking  # noqa: F401
from tests.test_activity_task_deletion import delete_task, linked_task
from tests.test_activity_type_merge import consolidate
from tests.test_completion_tracking import assert_replay_agrees
from tests.test_historical_activity_notes import assert_only_note_changed, inactive_recording
from tests.test_task_type_merge import category


def recording(client):
    return send(client, correction(client.get("/activity").json(), "add", 10, 11, 12,
                                   name="Outline", note="Original", device="seed"))


def reviewed(snapshot, *, kind="edit", start=None, end=None, **changes):
    row = snapshot["records"][0]
    return make(snapshot, kind, 14, target_id=row["id"], target_start_at=row["start_at"],
                target_source=snapshot["provenance"][str(row["id"])],
                expected_recording={"updated_at": row["updated_at"], "end_at": row["end_at"],
                                    "task_id": row["task_id"], "planned_block_id": row["planned_block_id"],
                                    "reporting_timezone": snapshot["reporting_timezone"]},
                effective={"mode": "range", "at": start or row["start_at"], "end": end or row["end_at"]},
                **changes)


@pytest.mark.parametrize("kind", ["edit", "delete"])
@pytest.mark.parametrize("remote", ["metadata", "shorten", "delete"])
@pytest.mark.parametrize("late", [False, True])
def test_an_older_form_cannot_replace_changed_history(tracking, kind, remote, late):
    initial = recording(tracking)
    row = initial["records"][0]
    draft = reviewed(initial, kind=kind, name="Draft", note="Original")
    change = correction(initial, "delete" if remote == "delete" else "edit", 10, 11, 13,
                        target_id=row["id"], device="phone", note="New note")
    if remote == "metadata":
        change["name"] = "Published"
    if remote == "shorten":
        change["effective"]["end"] = "2026-09-10T10:59:59.999999Z"
    if late:
        assert send(tracking, draft)["acknowledgement"]["outcome"] == "applied"
    saved = send(tracking, change)
    history = tracking.get("/change-history").json()
    rejected = send(tracking, draft)
    assert rejected["acknowledgement"]["outcome"] == ("superseded" if late else "conflict")
    assert send(tracking, draft)["cursor"] == rejected["cursor"]
    assert tracking.get("/change-history").json() == history
    final = assert_replay_agrees(tracking)
    assert final["records"] == saved["records"]
    if remote == "delete":
        assert not final["records"]
    else:
        assert final["records"] == [{
            **row, "name": change.get("name", row["name"]), "note": "New note",
            "updated_at": final["records"][0]["updated_at"],
            "end_at": change["effective"]["end"].replace("+00:00", "Z"),
        }]


def test_guard_checks_destination_but_allows_unrelated_activity_and_preserves_identity(tracking):
    base = recording(tracking)
    draft = reviewed(base, start=at(9), end=at(11, 30), name="Revised")
    send(tracking, correction(base, "add", 7, 8, 13, device="phone", name="Breakfast"))
    saved = send(tracking, draft)
    breakfast, revised = saved["records"]
    assert breakfast["name"] == "Breakfast"
    assert revised == {**base["records"][0], "updated_at": revised["updated_at"], "name": "Revised",
                       "start_at": "2026-09-10T09:00:00Z", "end_at": "2026-09-10T11:30:00Z"}
    assert send(tracking, draft)["cursor"] == saved["cursor"]
    # This was saved offline before the edit and only overlaps its new destination.
    send(tracking, correction(base, "add", 9, 10, 13, device="tablet", name="Walk"))
    final = assert_replay_agrees(tracking)
    assert final["records"][0] == breakfast
    assert final["records"][1]["name"] == "Walk"
    assert final["records"][2] == base["records"][0]
    assert final["operation_outcomes"][draft["operation_id"]]["outcome"] == "superseded"


def test_guard_rejects_an_unseen_destination_change_and_a_changed_reporting_zone(tracking):
    base = recording(tracking)
    new = send(tracking, correction(base, "add", 9, 10, 13, device="phone", name="Walk"))
    draft = reviewed(base, start=at(9))
    assert send(tracking, draft)["acknowledgement"]["outcome"] == "conflict"
    assert tracking.put("/activity/reporting-timezone", json={"timezone": "Asia/Singapore"}).is_success
    rejected = send(tracking, reviewed(base, name="Old zone", device="other"))
    assert rejected["acknowledgement"]["outcome"] == "conflict"
    assert rejected["records"] == new["records"]


def test_offline_chain_must_observe_the_previous_edit_even_from_the_same_device(tracking):
    base = recording(tracking)
    first = send(tracking, reviewed(base, name="First edit"))
    stale = reviewed(base, sequence=2, name="Outline", note="Draft")
    assert send(tracking, stale)["acknowledgement"]["outcome"] == "conflict"
    # An offline editor can see its own projected edit before it sees the server cursor.
    second = reviewed(first, sequence=3, action_at=at(15), note="Next edit", base_cursor=base["cursor"])
    saved = send(tracking, second)
    assert_only_note_changed(first, saved, "Next edit")
    assert_replay_agrees(tracking)


def test_reviewed_note_retains_the_inactive_task_plan_and_precise_range(tracking):
    before = inactive_recording(tracking, "archived")
    draft = reviewed(before, device="browser", note=None)
    assert_only_note_changed(before, send(tracking, draft), None)
    assert_replay_agrees(tracking)


def linked_recording(client, *, with_plan):
    if with_plan:
        _, task, plan = setup_plan(client)
    else:
        task = linked_task(client)
    past = send(client, correction(client.get("/activity").json(), "add", 10, 11, 12, device="seed",
                                   task_type_id=task["task_type_id"], task_id=task["id"],
                                   planned_block_id=plan["id"] if with_plan else None,
                                   name="Client review", note="Initial draft"))
    return send(client, make(past, "start", 13, device="timer", name="Reading"))


@pytest.mark.parametrize("kind", ["edit", "delete"])
@pytest.mark.parametrize("change", ["delete_task", "delete_plan", "reclassify_plan"])
def test_queued_correction_after_unlink_preserves_history_and_an_independent_stop(tracking, change, kind):
    base = linked_recording(tracking, with_plan=change != "delete_task")
    original = base["records"][0]
    draft = reviewed(base, kind=kind, **({"note": "Revised offline"} if kind == "edit" else {}))
    end = "2026-09-10T14:05:01.123456Z"
    stop = make(base, "stop", 15, sequence=2, stop_if_unchanged=True, effective={"mode": "instant", "at": end})
    if change == "delete_task":
        delete_task(tracking, original["task"])
    else:
        url = f"/days/2026-09-10/blocks/{original['planned_block_id']}"
        if change == "delete_plan":
            assert tracking.delete(url).status_code == 200
        else:
            assert tracking.patch(url, json={"task_type_id": category(tracking, "Reading")}).status_code == 200
    detached = tracking.get("/activity").json()
    row = detached["records"][0]
    removed = {"task_id": None, "task": None} if change == "delete_task" else {"planned_block_id": None}
    assert row == {**original, **removed}
    history = tracking.get("/change-history").json()
    rejected = send(tracking, draft)
    assert rejected["acknowledgement"]["outcome"] == "conflict"
    assert rejected["records"] == detached["records"]
    assert send(tracking, draft)["cursor"] == rejected["cursor"]
    assert tracking.get("/change-history").json() == history
    saved = send(tracking, stop)
    assert saved["current"] is None
    assert saved["records"] == [row, {**base["current"], "end_at": end}]
    assert send(tracking, stop)["cursor"] == saved["cursor"]
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("state", ["archived", "trashed", "renamed_plan"])
def test_queued_note_still_applies_when_the_links_survive(tracking, state):
    base = linked_recording(tracking, with_plan=True)
    draft = reviewed(base, note="Revised offline")
    original = base["records"][0]
    task_id = original["task_id"]
    if state == "archived":
        assert tracking.post(f"/tasks/{task_id}/complete").status_code == 200
        assert tracking.post("/tasks/archive-completed", json={"task_ids": [task_id]}).status_code == 204
    elif state == "trashed":
        assert tracking.delete(f"/tasks/{task_id}").status_code == 200
    else:
        url = f"/days/2026-09-10/blocks/{original['planned_block_id']}"
        assert tracking.patch(url, json={"name": "Renamed"}).status_code == 200
    latest = tracking.get("/activity").json()
    for link in ("task_id", "planned_block_id"):
        assert latest["records"][0][link] == original[link]
    assert_only_note_changed(latest, send(tracking, draft), "Revised offline")
    assert_replay_agrees(tracking)


def test_plan_unlink_preserves_an_applied_edit_and_allows_a_fresh_note(tracking):
    base = linked_recording(tracking, with_plan=True)
    saved = send(tracking, reviewed(base, name="Revised name"))
    plan_id = saved["records"][0]["planned_block_id"]
    assert tracking.delete(f"/days/2026-09-10/blocks/{plan_id}").status_code == 200
    detached = tracking.get("/activity").json()
    assert detached["records"][0]["name"] == "Revised name"
    fresh = reviewed(detached, device="other", action_at=at(15), note="Deliberate edit")
    assert_only_note_changed(detached, send(tracking, fresh), "Deliberate edit")
    assert_replay_agrees(tracking)


def test_removing_a_plan_cannot_resurrect_a_recording_already_deleted(tracking):
    base = linked_recording(tracking, with_plan=True)
    plan_id = base["records"][0]["planned_block_id"]
    removed = send(tracking, reviewed(base, kind="delete"))
    assert removed["records"] == [base["current"]]
    assert tracking.delete(f"/days/2026-09-10/blocks/{plan_id}").status_code == 200
    assert assert_replay_agrees(tracking)["records"] == removed["records"]


@pytest.mark.parametrize("field", ["target_id", "task_id", "planned_block_id"])
def test_guard_compares_the_recording_and_link_ids_even_when_all_are_present(tracking, field):
    base = linked_recording(tracking, with_plan=True)
    draft = reviewed(base, kind="delete")
    if field == "target_id":
        draft[field] = base["current"]["id"]
    else:
        draft["expected_recording"][field] += 1
    rejected = send(tracking, draft)
    assert rejected["acknowledgement"]["outcome"] == "conflict"
    assert rejected["records"] == base["records"]


def test_guard_resolves_a_queued_add_by_its_source_and_start(tracking):
    initial = tracking.get("/activity").json()
    saved = send(tracking, correction(initial, "add", 10, 11, 12, name="Draft"))
    queued = reviewed(saved, sequence=2, base_cursor=initial["cursor"], note="Revised offline")
    queued["target_id"] = -1
    assert_only_note_changed(saved, send(tracking, queued), "Revised offline")


def test_merge_preserves_the_guarded_edit_and_rejects_a_draft_from_before_the_merge(tracking):
    source, target = category(tracking, "writing"), category(tracking, "projects")
    base = send(tracking, correction(tracking.get("/activity").json(), "add", 10, 11, 12,
                                     task_type_id=source, device="seed"))
    changed = send(tracking, reviewed(base, start=at(9), name="Edited"))
    draft = reviewed(changed, device="other", name="Before merge", action_at=at(15))
    consolidate(tracking, source, target)
    assert send(tracking, draft)["acknowledgement"]["outcome"] == "conflict"
    final = assert_replay_agrees(tracking)
    row, = final["records"]
    assert row["id"] == base["records"][0]["id"]
    assert row["task_type_id"] == target
    assert row["name"] == "Edited" and row["start_at"] == "2026-09-10T09:00:00Z"


def test_recording_revision_requires_a_complete_ended_target(tracking):
    base = recording(tracking)
    draft = reviewed(base, name="Draft")
    for field in ("target_id", "target_start_at", "target_source"):
        invalid = {**draft, field: None}
        assert tracking.post("/activity/commands", json=invalid).status_code == 422
    for field in ("task_id", "planned_block_id"):
        invalid = {**draft, "expected_recording": draft["expected_recording"].copy()}
        del invalid["expected_recording"][field]
        assert tracking.post("/activity/commands", json=invalid).status_code == 422
    assert tracking.get("/activity").json()["cursor"] == base["cursor"]


@pytest.mark.parametrize("stale", [False, True])
def test_only_an_applied_edit_invalidates_record_as_planned_undo(tracking, stale):
    tracking.get("/activity")
    plan = tracking.post("/days/2026-09-10/blocks", json={
        "name": "Outline", "start_minute": 600, "end_minute": 660,
    }).json()["planned_blocks"][0]
    path = f"/planned-blocks/{plan['id']}"
    result = tracking.post(f"{path}/record-actual-as-planned", json={}).json()
    base = tracking.get("/activity").json()
    draft = reviewed(base, action_at=base["server_at"], name="Completed outline")
    if stale:
        draft["expected_recording"]["end_at"] = at(11, 1)
    saved = send(tracking, draft)
    assert saved["acknowledgement"]["outcome"] == ("conflict" if stale else "applied")
    undo = tracking.post(f"{path}/undo-record-actual-as-planned", json={"undo_token": result["undo_token"]})
    assert undo.status_code == (204 if stale else 422), undo.text
    assert assert_replay_agrees(tracking)["records"] == ([] if stale else saved["records"])


def test_postgres_concurrent_reviewed_edits_can_only_apply_once(tracking):
    if get_engine().dialect.name != "postgresql":
        pytest.skip("Requires independent PostgreSQL transactions")
    base = recording(tracking)
    barrier = Barrier(2)

    def submit(label):
        draft = reviewed(base, name=label, device=label)
        barrier.wait(timeout=10)
        return send(tracking, draft)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(submit, ("first", "second")))
    assert sorted(r["acknowledgement"]["outcome"] for r in replies) == ["applied", "conflict"]
    assert replies[0]["records"] == replies[1]["records"] == assert_replay_agrees(tracking)["records"]
