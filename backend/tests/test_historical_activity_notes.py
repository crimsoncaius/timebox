"""A Supporting Note can change without recording more time on an inactive Task."""

import pytest

from tests.test_activity_api import command
from tests.test_activity_planning import setup_plan
from tests.test_activity_reconciliation import at, correction, make, send, tracking  # noqa: F401
from tests.test_activity_task_deletion import linked_task
from tests.test_activity_type_merge import consolidate
from tests.test_completion_tracking import assert_replay_agrees
from tests.test_task_type_merge import category


def inactive_recording(client, state):
    _, task, plan = setup_plan(client)
    first = send(client, make(client.get("/activity").json(), "start", 10, 2, planned_block_id=plan["id"],
                              effective={"mode": "instant", "at": "2026-09-10T10:01:02.345678Z"}))
    send(client, make(first, "switch", 11, 3, sequence=2, name="Break", note="Unrelated",
                      effective={"mode": "instant", "at": "2026-09-10T11:02:03.123456Z"}))
    url = f"/tasks/{task['id']}"
    if state == "archived":
        assert client.post(f"{url}/complete").status_code == 200
        assert client.post("/tasks/archive-completed", json={"task_ids": [task["id"]]}).status_code == 204
    else:
        assert client.delete(url).status_code == 200
    return client.get("/activity").json()


def note_edit(snapshot, *, sequence=1, **fields):
    # Day sends the whole selection and exact observed instants, even for a note.
    row = snapshot["records"][0]
    return make(snapshot, "edit", 13, device="phone", sequence=sequence,
                effective={"mode": "range", "at": row["start_at"], "end": row["end_at"]},
                target_id=row["id"], target_start_at=row["start_at"],
                target_source=snapshot["provenance"][str(row["id"])],
                task_id=row["task_id"], task_type_id=row["task_type_id"], name=row["name"], **fields)


def assert_only_note_changed(before, after, note):
    original, *other = before["records"]
    assert after["acknowledgement"]["outcome"] == "applied"
    assert after["records"] == [
        {**original, "note": note, "updated_at": after["records"][0]["updated_at"]}, *other,
    ]
    assert after["current"] == before["current"]
    assert after["provenance"] == before["provenance"]


@pytest.mark.parametrize("state", ["archived", "trashed"])
@pytest.mark.parametrize("clear", [{"clear_fields": ["note"]}, {"note": None}], ids=["mobile", "web"])
def test_save_and_clear_preserve_the_inactive_task_and_plan(tracking, state, clear):
    before = inactive_recording(tracking, state)
    row = before["records"][0]
    assert row["planned_block_id"] is not None and row["note"] == "Outline first"
    url = f"/tasks/{row['task_id']}"
    task = tracking.get(url).json()
    assert task["archived_at" if state == "archived" else "deleted_at"]
    edit = note_edit(before, note="Reviewed sources")
    saved = send(tracking, edit)
    assert_only_note_changed(before, saved, "Reviewed sources")
    assert send(tracking, edit)["cursor"] == saved["cursor"]
    stale = {**note_edit(before, note="Another draft"), "device_id": "tablet"}
    assert tracking.post("/activity/commands", json=stale).status_code == 422
    day = tracking.get("/days/2026-09-10").json()
    assert day["actual_blocks"][0]["actual_block"] == saved["records"][0]
    assert day["planned_blocks"][0]["note"] == "Outline first"

    cleared = send(tracking, note_edit(saved, sequence=2, **clear))
    assert_only_note_changed(saved, cleared, None)
    assert tracking.get(url).json() == task
    assert_replay_agrees(tracking)


def test_completion_allows_an_ended_note_but_never_a_stale_running_edit(tracking):
    task = linked_task(tracking)
    running = send(tracking, make(tracking.get("/activity").json(), "start", 10, task_id=task["id"]))
    assert tracking.post(f"/tasks/{task['id']}/complete").status_code == 200
    stopped = tracking.get("/activity").json()
    row, = stopped["records"]
    stale = command(running, "edit", device="phone", action_at=stopped["server_at"],
                    effective={"mode": "range", "at": row["start_at"]}, name="Renamed", note="Stale")
    rejected = tracking.post("/activity/commands", json=stale)
    assert rejected.status_code == 422 and "reopen" in rejected.text
    assert tracking.get("/activity").json()["records"] == [row]
    assert tracking.post("/tasks/archive-completed", json={"task_ids": [task["id"]]}).status_code == 204
    archived = tracking.get("/activity").json()
    edit = command(archived, "edit", device="phone", target_id=row["id"], note="Done",
                   effective={"mode": "range", "at": row["start_at"], "end": row["end_at"]})
    saved = send(tracking, edit)
    assert_only_note_changed(archived, saved, "Done")
    restart = command(saved, "start", device="other", task_id=task["id"], note="More work")
    assert tracking.post("/activity/commands", json=restart).status_code == 422
    assert assert_replay_agrees(tracking)["current"] is None


def test_offline_note_keeps_the_surviving_type_and_an_independent_stop(tracking):
    task = linked_task(tracking)
    past = send(tracking, correction(tracking.get("/activity").json(), "add", 7, 8, 9,
                                    task_id=task["id"], task_type_id=task["task_type_id"], note="First"))
    base = send(tracking, make(past, "start", 10, sequence=2, name="Reading"))
    edit = note_edit(base, note="Second", clear_fields=["name"])
    stop = make(base, "stop", 14, device="phone", sequence=2)
    assert tracking.delete(f"/tasks/{task['id']}").status_code == 200
    survivor = category(tracking, "Work")
    consolidate(tracking, task["task_type_id"], survivor)
    merged = tracking.get("/activity").json()
    assert merged["records"][0]["task_type_id"] == survivor
    saved = send(tracking, edit)
    assert_only_note_changed(merged, saved, "Second")
    ended = send(tracking, stop)
    assert ended["current"] is None
    assert ended["records"] == [
        saved["records"][0],
        {**base["current"], "end_at": "2026-09-10T14:00:00Z"},
    ]
    final_type = category(tracking, "Projects")
    consolidate(tracking, survivor, final_type)
    replayed = assert_replay_agrees(tracking)["records"][0]
    assert replayed["task_type_id"] == final_type and replayed["note"] == "Second"


@pytest.mark.parametrize("state", ["archived", "trashed"])
def test_note_cannot_authorize_other_edits_or_new_time_on_an_inactive_task(tracking, state):
    base = inactive_recording(tracking, state)
    row = base["records"][0]
    edit = note_edit(base, note="Should not save")
    other = category(tracking, "Different")
    for change in ({"name": "Renamed"}, {"clear_fields": ["name"]}, {"task_type_id": other},
                   {"task_type_id": 0}, {"task_type_path": "New category"},
                   {"planned_block_id": None}, {"planned_block_id": row["planned_block_id"]},
                   {"effective": {**edit["effective"], "at": at(10)}},
                   {"effective": {**edit["effective"], "end": at(11, 1)}},
                   {"effective": {**edit["effective"], "end": at(12)}},
                   {"effective": {"mode": "range", "at": row["start_at"]}}):
        assert tracking.post("/activity/commands", json={**edit, **change}).status_code == 422, change
    link = {"task_id": row["task_id"], "task_type_id": row["task_type_id"], "note": "New"}
    for request in (correction(base, "add", 8, 9, 14, device="other", **link),
                    make(base, "switch", 14, device="other", **link)):
        assert tracking.post("/activity/commands", json=request).status_code == 422
    unchanged = tracking.get("/activity").json()
    assert unchanged["cursor"] == base["cursor"]
    assert unchanged["records"] == base["records"]
    unlinked = send(tracking, correction(base, "add", 8, 9, 14, device="other", name="Unlinked",
                                         task_type_id=row["task_type_id"]))
    relink = correction(unlinked, "edit", 8, 9, 15, device="other", sequence=2,
                        target_id=unlinked["records"][0]["id"], **link)
    assert tracking.post("/activity/commands", json=relink).status_code == 422
    assert assert_replay_agrees(tracking)["records"] == unlinked["records"]


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("change", ["delete", "shorten", "unlink"])
def test_stale_note_cannot_replace_a_changed_or_deleted_recording(tracking, late, change):
    base = inactive_recording(tracking, "trashed")
    edit = note_edit(base, note="Stale draft")
    if change == "shorten":
        # A backdated Switch leaves the original owner and start but changes its end.
        remote = make(base, "switch", 10, 30, action_at=at(12), device="tablet", name="Replacement")
    else:
        remote = {**note_edit(base, note="Other note"), "device_id": "tablet", "action_at": at(12)}
        if change == "delete":
            remote["kind"] = "delete"
        else:
            remote["task_id"] = None
    if late:
        assert send(tracking, edit)["acknowledgement"]["outcome"] == "applied"
    changed = send(tracking, remote)
    if late:
        assert send(tracking, edit)["acknowledgement"]["outcome"] == "superseded"
    else:
        assert tracking.post("/activity/commands", json=edit).status_code == 422
    final = assert_replay_agrees(tracking)
    assert final["cursor"] == changed["cursor"]
    if change == "delete":
        assert final["records"] == [base["current"]]
    elif change == "shorten":
        assert final["records"][0] == {**base["records"][0], "end_at": "2026-09-10T10:30:00Z"}
        assert final["current"]["name"] == "Replacement"
    else:
        assert final["records"][0]["task_id"] is None
        assert final["records"][0]["note"] == "Other note"
