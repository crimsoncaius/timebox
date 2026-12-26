"""A Current Activity editor may outlive the running Actual Block it opened."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.db.session import get_engine
from tests.test_activity_reconciliation import at, make, send, tracking  # noqa: F401
from tests.test_task_type_merge import category, merge, preview


def start(client, **fields):
    return send(client, make(client.get("/activity").json(), "start", 10, device="phone",
                             note="Original", **fields))


def note_edit(snapshot, text, *, action=13, device="phone", sequence=2, legacy=False):
    current = snapshot["current"]
    fields = {"note": text} if text else {"clear_fields": ["note"]}
    if legacy:
        fields.update(name=current["name"], task_type_id=current["task_type_id"])
    else:
        fields["current_note_only"] = True
    return make(snapshot, "edit", action, sequence=sequence, device=device,
                effective={"mode": "range", "at": current["start_at"]},
                target_source=snapshot["provenance"][str(current["id"])],
                target_start_at=current["start_at"], **fields)


def description_edit(snapshot, text="Draft"):
    row = snapshot["current"]
    return f"/tasks/{row['task_id']}/current-description", {
        "activity_id": row["id"], "start_at": row["start_at"],
        "expected_description": "Original description", "description": text,
    }


def linked_task(client, title="First task"):
    return client.post("/tasks", json={"title": title, "description": "Original description"}).json()


@pytest.mark.parametrize("transition", ["stop", "switch"])
@pytest.mark.parametrize("legacy", [False, True])
def test_stale_note_cannot_reopen_or_replace_recorded_time(tracking, transition, legacy):
    base = start(tracking, name="A")
    fields = {"task_id": linked_task(tracking, "B")["id"], "note": "Keep B"} if transition == "switch" else {}
    saved = send(tracking, make(base, transition, 12, device="tablet", **fields))
    response = tracking.post("/activity/commands", json=note_edit(base, "Stale", legacy=legacy))
    assert response.status_code == 422 and "Current Activity changed" in response.text
    final = tracking.get("/activity").json()
    assert final["cursor"] == saved["cursor"]
    assert final["current"] == saved["current"]
    assert final["records"] == saved["records"]


@pytest.mark.parametrize("transition", ["stop", "switch"])
def test_delayed_transition_cannot_be_painted_over_by_a_note(tracking, transition):
    base = start(tracking, name="A")
    note = note_edit(base, "Draft")
    assert send(tracking, note)["current"]["note"] == "Draft"
    fields = {"name": "B", "note": "Keep B"} if transition == "switch" else {}
    saved = send(tracking, make(base, transition, 12, device="tablet", **fields))
    assert saved["records"][0]["end_at"] == "2026-09-10T12:00:00Z"
    if transition == "stop":
        assert len(saved["records"]) == 1 and saved["current"] is None
    else:
        assert len(saved["records"]) == 2 and saved["current"]["note"] == "Keep B"
    retried = send(tracking, note)
    assert retried["acknowledgement"]["outcome"] == "superseded"
    assert retried["records"] == saved["records"]


@pytest.mark.parametrize("action", [11, 14])
@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("correction", [{"note": "Corrected"}, {"name": "New name"}, {"start": 9}])
def test_stale_note_does_not_reverse_an_intervening_correction(tracking, action, legacy, correction):
    base = start(tracking, name="A")
    saved = send(tracking, make(base, "edit", 12, device="tablet",
        effective={"mode": "range", "at": at(correction.get("start", 10))},
        **{key: value for key, value in correction.items() if key != "start"}))
    stale = note_edit(base, None, action=action, legacy=legacy)
    assert tracking.post("/activity/commands", json=stale).status_code == 422
    assert tracking.get("/activity").json()["records"] == saved["records"]


def test_note_save_and_clear_keep_exact_time_identity_and_plan(tracking):
    type_id = tracking.post("/task-types", json={"name": "Reading"}).json()["id"]
    day = tracking.post("/days/2026-09-10/blocks", json={"lane": "planned", "task_type_id": type_id,
        "start_minute": 600, "end_minute": 660, "name": "Read", "note": "Original"}).json()
    plan_id = day["planned_blocks"][0]["id"]
    base = start(tracking, planned_block_id=plan_id)
    note = note_edit(base, "Keep the margins")
    saved = send(tracking, note)
    assert saved["acknowledgement"]["outcome"] == "applied"
    assert saved["current"] == {**base["current"], "note": "Keep the margins",
                                "updated_at": saved["current"]["updated_at"]}
    assert send(tracking, note)["cursor"] == saved["cursor"]
    cleared = send(tracking, note_edit(saved, None, action=14, sequence=3))
    assert cleared["current"]["note"] is None
    assert cleared["current"]["planned_block_id"] == plan_id
    assert tracking.get("/activity").json()["records"] == cleared["records"]


def test_note_replay_keeps_a_subsequent_task_type_merge(tracking):
    original, replacement = category(tracking, "Drafting"), category(tracking, "Writing")
    base = start(tracking, name="A", task_type_id=original)
    saved = send(tracking, note_edit(base, "Keep me"))
    assert merge(tracking, preview(tracking, original, replacement)).status_code == 200
    stopped = send(tracking, make(saved, "stop", 14, device="tablet"))
    record, = stopped["records"]
    assert record["id"] == base["current"]["id"]
    assert record["task_type_id"] == replacement and record["note"] == "Keep me"


def test_note_only_cannot_change_selection_timing_or_a_task(tracking):
    base = start(tracking, name="A")
    note = note_edit(base, "Draft")
    for extra in [{"name": "B"}, {"task_id": linked_task(tracking)["id"]}, {"target_id": 12},
                  {"note": None}, {"clear_fields": ["note"]}, {"target_source": None},
                  {"effective": {"mode": "range", "at": at(9)}}, {"kind": "stop"}]:
        assert tracking.post("/activity/commands", json={**note, **extra}).status_code == 422
    assert tracking.get("/activity").json()["records"] == base["records"]


def test_note_cannot_replace_an_unseen_edit_from_the_same_installation(tracking):
    base = start(tracking, name="A")
    saved = send(tracking, note_edit(base, "First", action=11))
    stale = note_edit(base, "Second", sequence=3)
    assert tracking.post("/activity/commands", json=stale).status_code == 422
    assert tracking.get("/activity").json()["records"] == saved["records"]


def test_note_only_does_not_accept_a_linked_activity(tracking):
    base = start(tracking, task_id=linked_task(tracking)["id"])
    assert tracking.post("/activity/commands", json=note_edit(base, "Stale")).status_code == 422
    assert tracking.get("/activity").json()["records"] == base["records"]


def test_unrelated_history_does_not_block_the_note_and_ended_notes_are_still_editable(tracking):
    base = start(tracking, name="A")
    send(tracking, make(base, "add", 11, device="tablet", name="Earlier",
                        effective={"mode": "range", "at": at(8), "end": at(9)}))
    saved = send(tracking, note_edit(base, "Keep this"))
    assert saved["current"]["note"] == "Keep this"
    switched = send(tracking, make(saved, "switch", 14, device="tablet", sequence=2, name="B"))
    edited = send(tracking, make(switched, "edit", 15, sequence=3, device="phone",
                                 target_id=base["current"]["id"], note="Edited in Day",
                                 effective={"mode": "range", "at": at(10), "end": at(14)}))
    assert edited["current"] == switched["current"]
    assert edited["records"][1]["note"] == "Edited in Day"
    assert edited["records"][1]["end_at"] == switched["current"]["start_at"]


def test_description_changes_only_the_running_task_and_checks_the_original_text(tracking):
    task = linked_task(tracking)
    base = start(tracking, task_id=task["id"])
    path, edit = description_edit(base)
    saved = tracking.patch(path, json=edit)
    assert saved.status_code == 200 and saved.json()["description"] == "Draft"
    assert tracking.get("/activity").json()["records"] == base["records"]
    assert tracking.patch(path, json={**edit, "description": "Stale"}).status_code == 409
    assert tracking.get(f"/tasks/{task['id']}").json()["description"] == "Draft"


@pytest.mark.parametrize("change", ["stop", "switch", "relink", "same_task_new_activity"])
def test_task_description_requires_the_exact_activity_and_link(tracking, change):
    task, other = linked_task(tracking), linked_task(tracking, "Second task")
    base = start(tracking, task_id=task["id"])
    path, edit = description_edit(base)
    if change == "relink":
        command = make(base, "edit", 12, task_id=other["id"], effective={"mode": "range", "at": at(10)})
    elif change == "stop":
        command = make(base, "stop", 12)
    else:
        command = make(base, "switch", 12, task_id=(other if change == "switch" else task)["id"])
    saved = send(tracking, command)
    assert tracking.patch(path, json=edit).status_code == 409
    for item in [task, other]:
        assert tracking.get(f"/tasks/{item['id']}").json()["description"] == "Original description"
    assert tracking.get("/activity").json()["records"] == saved["records"]


@pytest.mark.parametrize("linked", [False, True])
def test_postgres_competing_notes_have_only_one_winner(tracking, linked):
    if get_engine().dialect.name != "postgresql":
        pytest.skip("Requires actual PostgreSQL transactions")
    base = start(tracking, task_id=linked_task(tracking)["id"] if linked else None)
    barrier = Barrier(2)

    def save(device):
        barrier.wait(timeout=10)
        if linked:
            path, edit = description_edit(base, device)
            return tracking.patch(path, json=edit).status_code
        return tracking.post("/activity/commands", json=note_edit(base, device, device=device)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(save, ["one", "two"]))
    assert sorted(statuses) == [200, 409 if linked else 422]
    expected = ["one", "two"][statuses.index(200)]
    current = tracking.get("/activity").json()["current"]
    assert current["id"] == base["current"]["id"]
    if linked:
        assert tracking.get(f"/tasks/{current['task_id']}").json()["description"] == expected
    else:
        assert current["note"] == expected


@pytest.mark.parametrize("transition", ["stop", "switch"])
@pytest.mark.parametrize("linked", [False, True])
def test_postgres_notes_racing_a_transition_preserve_the_transition(tracking, linked, transition):
    if get_engine().dialect.name != "postgresql":
        pytest.skip("Requires actual PostgreSQL transactions")
    task = linked_task(tracking)
    other = linked_task(tracking, "B")
    base = start(tracking, task_id=task["id"] if linked else None)
    fields = {"task_id": other["id"], "note": "Keep B"} if transition == "switch" else {}
    command = make(base, transition, 12, device="tablet", **fields)
    barrier = Barrier(2)

    def submit(saving):
        barrier.wait(timeout=10)
        if not saving:
            return tracking.post("/activity/commands", json=command)
        if linked:
            path, edit = description_edit(base)
            return tracking.patch(path, json=edit)
        return tracking.post("/activity/commands", json=note_edit(base, "Draft"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        saved, transitioned = pool.map(submit, [True, False])
    assert transitioned.status_code == 200, transitioned.text
    assert saved.status_code in (200, 409 if linked else 422), saved.text
    final = tracking.get("/activity").json()
    assert final["records"][0]["id"] == base["current"]["id"]
    assert final["records"][0]["end_at"] == "2026-09-10T12:00:00Z"
    if transition == "stop":
        assert final["current"] is None and len(final["records"]) == 1
    else:
        assert len(final["records"]) == 2
        assert final["current"]["task_id"] == other["id"]
        assert final["current"]["note"] == "Keep B"
    assert tracking.get(f"/tasks/{other['id']}").json()["description"] == "Original description"
    if linked:
        expected = "Draft" if saved.status_code == 200 else "Original description"
        assert tracking.get(f"/tasks/{task['id']}").json()["description"] == expected
