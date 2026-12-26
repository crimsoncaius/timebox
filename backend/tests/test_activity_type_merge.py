"""A Task Type merge changes classification without changing the recorded timeline."""

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.activity import ActivityOperation, ActivityState
from app.services import activity_reconciliation, quick_tracking, task_type_merge
from tests.test_activity_reconciliation import at, make, send, tracking  # noqa: F401
from tests.test_activity_task_deletion import delete_task, old_deletion, replace_task
from tests.test_completion_tracking import assert_replay_agrees
from tests.test_current_activity_notes import note_edit
from tests.test_quick_tracking import interpreted
from tests.test_task_type_merge import category, merge, preview


def consolidate(client, source, target):
    plan = preview(client, source, target)
    response = merge(client, plan)
    assert response.status_code == 200, response.text
    return plan


def legacy_merge(client, source, target):
    # Older servers rewrote the classifications in place without updating
    # digests or the timestamp in the journal. Recreate their persisted state.
    with Session(get_engine()) as db:
        intents = dict(db.execute(select(ActivityOperation.operation_id, ActivityOperation.intent)).all())
        old = db.get(ActivityState, 1).reconciliation
    consolidate(client, source, target)
    with Session(get_engine()) as db:
        for op in db.scalars(select(ActivityOperation)):
            op.intent = task_type_merge._remap(intents[op.operation_id], {source: target})
        old.pop("merge_guards_checked", None)
        db.get(ActivityState, 1).reconciliation = task_type_merge._remap(old, {source: target})
        db.commit()


def unrelated_write(client, snapshot):
    send(client, make(snapshot, "add", 12, device="other", target_id=None, name="Lunch",
                      effective={"mode": "range", "at": "2026-09-09T12:00:00Z", "end": "2026-09-09T12:15:00Z"}))
    after = client.get("/activity").json()
    assert after["records"][0]["name"] == "Lunch"
    assert after["records"][1:] == snapshot["records"]
    assert after["current"] == snapshot["current"]
    return after


def trends(client):
    report = client.get("/trends?period=day&anchor=2026-09-10").json()
    return {row["path"]: row["duration_seconds"] for row in report["types"]}


def switch_and_undo(client, **selection):
    reading, writing = category(client, "reading"), category(client, "writing")
    first = send(client, make(client.get("/activity").json(), "start", 8, task_type_id=reading,
                              name="Read", note="Chapter one", **selection))
    switch = make(first, "switch", 9, sequence=2, task_type_id=writing, name="Write")
    switched = send(client, switch)
    undo = make(switched, "undo_switch", 9, 5, sequence=3, undo_operation_id=switch["operation_id"])
    return first, switched, undo


@pytest.mark.parametrize("merge_reading", [False, True])
@pytest.mark.parametrize("when", ["queued_undo", "running", "stopped"])
def test_switch_undo_survives_merge_of_either_activity(tracking, merge_reading, when):
    first, switched, undo = switch_and_undo(tracking)
    source = (first if merge_reading else switched)["current"]["task_type_id"]
    if when != "queued_undo":
        restored = send(tracking, undo)
        assert restored["records"] == first["records"]
        if when == "stopped":
            send(tracking, make(restored, "stop", 10, sequence=4))
            assert trends(tracking) == {"reading": 7200}
    plan = consolidate(tracking, source, category(tracking, "work"))
    assert plan["actual_block_count"] == int(merge_reading or when == "queued_undo")
    if when == "queued_undo":
        send(tracking, undo)
    merged = tracking.get("/activity").json()
    if when != "stopped":
        assert merged["current"]["id"] == first["current"]["id"]
        stop = make(merged, "stop", 10, sequence=4)
        merged = send(tracking, stop)
        assert send(tracking, stop)["cursor"] == merged["cursor"]
    after = unrelated_write(tracking, merged)
    row, = after["records"][1:]
    assert (row["id"], row["name"], row["note"]) == (first["current"]["id"], "Read", "Chapter one")
    assert after["current"] is None
    assert trends(tracking) == {"work" if merge_reading else "reading": 7200}
    assert send(tracking, undo)["acknowledgement"]["outcome"] == "applied"
    assert_replay_agrees(tracking)


def test_undone_start_stays_empty_and_accepts_another_start(tracking):
    source = category(tracking, "writing")
    start = make(tracking.get("/activity").json(), "start", 8, task_type_id=source)
    first = send(tracking, start)
    send(tracking, make(first, "undo_switch", 9, sequence=2, undo_operation_id=start["operation_id"]))
    assert consolidate(tracking, source, category(tracking, "work"))["actual_block_count"] == 0
    empty = tracking.get("/activity").json()
    assert empty["records"] == []
    next_start = send(tracking, make(empty, "start", 10, sequence=3, name="Read"))
    assert [row["name"] for row in next_start["records"]] == ["Read"]


def test_merge_rolls_back_alias_and_guards_together(tracking, monkeypatch):
    first, switched, undo = switch_and_undo(tracking)
    restored = send(tracking, undo)
    plan = preview(tracking, switched["current"]["task_type_id"], category(tracking, "work"))
    rewrite = task_type_merge.journal.rewrite_references

    def fail_after_write(db, *args):
        rewrite(db, *args)
        db.flush()
        raise ValueError("Interrupted merge")

    monkeypatch.setattr(task_type_merge.journal, "rewrite_references", fail_after_write)
    assert merge(tracking, plan).status_code == 422
    after = tracking.get("/activity").json()
    assert after["cursor"] == restored["cursor"]
    assert after["records"] == first["records"]
    assert "writing" in {t["name"] for t in after["task_types"]}
    send(tracking, make(after, "stop", 10, sequence=4))
    assert trends(tracking) == {"reading": 7200}


def test_postgres_merge_serializes_with_a_remote_stop(tracking):
    if get_engine().dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL request admission")
    _, switched, undo = switch_and_undo(tracking)
    restored = send(tracking, undo)
    plan = preview(tracking, switched["current"]["task_type_id"], category(tracking, "work"))
    barrier = Barrier(2)

    def stop():
        barrier.wait(timeout=10)
        return send(tracking, make(restored, "stop", 10, device="phone"))

    with ThreadPoolExecutor(1) as pool:
        stopped = pool.submit(stop)
        barrier.wait(timeout=10)
        assert merge(tracking, plan).status_code == 200
        assert stopped.result(timeout=15)["current"] is None
    after = unrelated_write(tracking, tracking.get("/activity").json())
    # The remote Stop supersedes only the open tail of the restored activity.
    assert after["operation_outcomes"][undo["operation_id"]]["outcome"] == "superseded"
    assert trends(tracking) == {"reading": 7200}


@pytest.mark.parametrize("delivered", [False, True])
def test_merge_never_revives_undo_superseded_by_a_device_edit(tracking, delivered):
    _, switched, undo = switch_and_undo(tracking)
    if delivered:
        send(tracking, undo)
    edited = send(tracking, make(switched, "edit", 9, device="phone", action_at=at(9, 2), note="New",
                                 effective={"mode": "range", "at": at(9)}))
    consolidate(tracking, edited["current"]["task_type_id"], category(tracking, "work"))
    if not delivered:
        assert tracking.post("/activity/commands", json=undo).status_code == 422
    after = unrelated_write(tracking, tracking.get("/activity").json())
    assert after["current"]["note"] == "New"
    if delivered:
        assert after["operation_outcomes"][undo["operation_id"]]["outcome"] == "superseded"


@pytest.mark.parametrize("queued", [False, True])
def test_first_read_after_legacy_merge_restores_provable_undo(tracking, queued):
    first, switched, undo = switch_and_undo(tracking)
    if not queued:
        send(tracking, undo)
    legacy_merge(tracking, switched["current"]["task_type_id"], category(tracking, "work"))
    fresh = tracking.get("/activity").json()
    if queued:
        fresh = send(tracking, undo)
    assert fresh["records"] == first["records"]
    assert [part["record_id"] for part in fresh["coverage"]] == [first["current"]["id"]]
    assert tracking.get("/activity").json()["cursor"] == fresh["cursor"]
    send(tracking, make(fresh, "stop", 10, sequence=4))
    assert trends(tracking) == {"reading": 7200}


def test_legacy_repair_does_not_assume_every_guard_mismatch_is_a_merge(tracking):
    _, switched, undo = switch_and_undo(tracking)
    send(tracking, undo)
    # A device with an earlier action time changed the guarded scope. The
    # original digest must remain invalid, even with the captured type restored.
    send(tracking, make(switched, "edit", 9, device="phone", action_at=at(9, 2),
                        effective={"mode": "range", "at": at(9)}, note="Keep"))
    legacy_merge(tracking, switched["current"]["task_type_id"], category(tracking, "work"))
    after = send(tracking, make(tracking.get("/activity").json(), "stop", 10, sequence=4))
    assert after["operation_outcomes"][undo["operation_id"]]["outcome"] == "superseded"
    assert after["records"][-1]["note"] == "Keep"
    assert trends(tracking) == {"reading": 3600, "work": 3600}


def test_legacy_repair_leaves_already_superseded_time_for_review(tracking):
    _, switched, undo = switch_and_undo(tracking)
    send(tracking, undo)
    legacy_merge(tracking, switched["current"]["task_type_id"], category(tracking, "work"))
    # An old server already replayed the stale guard and saved different time.
    # Even an exact digest match with the old ID cannot undo that decision.
    with Session(get_engine()) as db:
        state = db.get(ActivityState, 1)
        activity_reconciliation.materialize(db, state, list(db.scalars(select(ActivityOperation))))
        db.commit()
    after = unrelated_write(tracking, tracking.get("/activity").json())
    assert after["current"]["name"] == "Write"
    assert after["operation_outcomes"][undo["operation_id"]]["outcome"] == "superseded"
    assert_replay_agrees(tracking)


def test_legacy_merge_is_repaired_before_task_detachment(tracking):
    task = tracking.post("/tasks", json={"title": "Reading list"}).json()
    first, switched, undo = switch_and_undo(tracking, task_id=task["id"], selection_snapshot=True)
    send(tracking, undo)
    legacy_merge(tracking, switched["current"]["task_type_id"], category(tracking, "work"))
    delete_task(tracking, task)
    fresh = tracking.get("/activity").json()
    assert fresh["current"] == {**first["current"], "task_id": None, "task": None}
    send(tracking, make(fresh, "stop", 10, sequence=4))
    assert trends(tracking) == {"reading": 7200}


@pytest.fixture
def quick_command(monkeypatch):
    # Keep all three interpreted times on one Reporting Day, even near midnight.
    monkeypatch.setattr(quick_tracking, "utc_now", lambda: dt.datetime.fromisoformat(at(10)))
    monkeypatch.setattr(quick_tracking.providers, "decisions_ready", lambda: False)

    def command(snapshot, kind, minutes, sequence, message='Track work named "Draft"'):
        result = interpreted(monkeypatch, minutes=minutes, task_type="work", message=message)
        request = result["request_id"]
        body = make(snapshot, kind, 10, sequence, sequence=sequence, quick_tracking_id=request,
                    operation_id=request, task_type_id=result["task_type_id"], selection_snapshot=True,
                    name=result["block_name"], task_id=result["task_id"],
                    effective={"mode": "range" if kind == "edit" else "instant", "at": result["effective_at"]})
        if kind == "edit":
            current = snapshot["current"]
            body.update(target_source=snapshot["provenance"][str(current["id"])], target_start_at=current["start_at"])
        return body

    return command


@pytest.mark.parametrize("minutes", [15, 40])
@pytest.mark.parametrize("when", ["queued_edit", "running", "stopped"])
def test_merge_preserves_quick_start_correction(tracking, quick_command, minutes, when):
    work, focus = category(tracking, "work"), category(tracking, "focus")
    start = quick_command(tracking.get("/activity").json(), "start", 30, 1)
    first = send(tracking, start)
    edit = quick_command(first, "edit", minutes, 2)
    if when != "queued_edit":
        corrected = send(tracking, edit)
        if when == "stopped":
            send(tracking, make(corrected, "stop", 9, 58, sequence=3, action_at=at(10, 3)))
            assert trends(tracking) == {"work": (minutes - 2) * 60}
    consolidate(tracking, work, focus)
    if when == "queued_edit":
        # The captured selection must still match the interpretation byte for byte.
        assert tracking.post("/activity/commands", json={**edit, "task_type_id": focus}).status_code == 422
        send(tracking, edit)
    after = unrelated_write(tracking, tracking.get("/activity").json())
    if when != "stopped":
        after = send(tracking, make(after, "stop", 9, 58, sequence=3, action_at=at(10, 3)))
    row = after["records"][-1]
    assert (row["id"], row["task_type_id"], row["name"]) == (first["current"]["id"], focus, "Draft")
    assert trends(tracking) == {"focus": (minutes - 2) * 60}
    assert send(tracking, edit)["acknowledgement"]["outcome"] == "applied"
    assert send(tracking, start)["records"] == after["records"]
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("merge_again", [False, True])
def test_legacy_correction_and_its_undo_survive_replay(tracking, quick_command, merge_again):
    work, focus = category(tracking, "work"), category(tracking, "focus")
    first = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    edit = quick_command(first, "edit", 15, 2)
    corrected = send(tracking, edit)
    legacy_merge(tracking, work, focus)
    final = focus
    if merge_again:
        final = category(tracking, "writing")
        consolidate(tracking, focus, final)
    after = unrelated_write(tracking, tracking.get("/activity").json())
    assert after["current"]["start_at"] == corrected["current"]["start_at"]
    restored = send(tracking, make(after, "undo_switch", 13, sequence=3, undo_operation_id=edit["operation_id"]))
    assert restored["current"]["task_type_id"] == final
    assert restored["current"]["start_at"] == first["current"]["start_at"]
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("minutes", [15, 40])
@pytest.mark.parametrize("correct_again", [False, True])
def test_legacy_remote_stop_keeps_the_materialized_quick_correction(tracking, quick_command, minutes, correct_again):
    work, focus = category(tracking, "work"), category(tracking, "focus")
    first = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    if correct_again:
        first = send(tracking, quick_command(first, "edit", 25, 2))
    edit = quick_command(first, "edit", minutes, 3 if correct_again else 2)
    corrected = send(tracking, edit)
    stopped = send(tracking, make(corrected, "stop", 9, 58, device="phone", action_at=at(10, 4)))
    # A remote Stop replaces the open tail, leaving the corrected start in place.
    assert stopped["operation_outcomes"][edit["operation_id"]]["outcome"] == "superseded"
    assert trends(tracking) == {"work": (minutes - 2) * 60}
    legacy_merge(tracking, work, focus)
    fresh = tracking.get("/activity").json()
    row, = fresh["records"]
    assert row["start_at"] == corrected["current"]["start_at"]
    assert row["id"] == first["current"]["id"]
    assert row["task_type_id"] == focus
    part, = [part for part in fresh["coverage"] if part["record_id"] == row["id"]]
    assert part["order"][-1] == edit["operation_id"]
    after = unrelated_write(tracking, fresh)
    assert trends(tracking) == {"focus": (minutes - 2) * 60}
    assert after["operation_outcomes"][edit["operation_id"]]["outcome"] == "superseded"
    assert send(tracking, edit)["acknowledgement"]["outcome"] == "superseded"
    undo = make(after, "undo_switch", 10, 5, sequence=4, undo_operation_id=edit["operation_id"])
    assert tracking.post("/activity/commands", json=undo).status_code == 422
    assert_replay_agrees(tracking)


def test_legacy_repair_requires_the_saved_block_to_confirm_the_corrected_start(tracking, quick_command):
    work, focus, final = (category(tracking, name) for name in ("work", "focus", "writing"))
    first = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    edit = quick_command(first, "edit", 15, 2)
    corrected = send(tracking, edit)
    send(tracking, make(corrected, "stop", 9, 58, device="phone", action_at=at(10, 3)))
    legacy_merge(tracking, work, focus)
    # The old server already lost the correction during replay. A second
    # merge gives the uncorrected record a matching merge timestamp.
    with Session(get_engine()) as db:
        activity_reconciliation.materialize(db, db.get(ActivityState, 1), list(db.scalars(select(ActivityOperation))))
        db.commit()
    legacy_merge(tracking, focus, final)
    after = unrelated_write(tracking, tracking.get("/activity").json())
    assert after["records"][-1]["start_at"] == first["current"]["start_at"]
    assert after["operation_outcomes"][edit["operation_id"]]["outcome"] == "superseded"
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("minutes", [15, 40])
@pytest.mark.parametrize("stopped", [False, True])
def test_legacy_merge_replaces_the_correction_but_keeps_any_remaining_gap(tracking, quick_command, minutes, stopped):
    work, focus = category(tracking, "work"), category(tracking, "focus")
    first = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    edit = quick_command(first, "edit", minutes, 2)
    corrected = send(tracking, edit)
    # The new owner keeps the ID and corrected start. For a later start the
    # correction still owns a gap. An earlier start is now fully displaced.
    replacement = make(corrected, "edit", 10, 3, device="phone", note="New",
                       effective={"mode": "range", "at": corrected["current"]["start_at"]})
    changed = send(tracking, replacement)
    assert changed["operation_outcomes"][edit["operation_id"]]["outcome"] == "superseded"
    if stopped:
        send(tracking, make(changed, "stop", 9, 58, device="phone", sequence=2, action_at=at(10, 4)))
    legacy_merge(tracking, work, focus)
    with Session(get_engine()) as db:
        original = db.get(ActivityOperation, edit["operation_id"]).intent["correction_guard"]
    after = unrelated_write(tracking, tracking.get("/activity").json())
    assert after["records"][-1]["note"] == "New"
    assert after["operation_outcomes"][edit["operation_id"]]["outcome"] == "superseded"
    if not stopped:
        send(tracking, make(after, "stop", 9, 58, device="phone", sequence=2, action_at=at(10, 4)))
    assert trends(tracking) == {"focus": (minutes - 2) * 60}
    with Session(get_engine()) as db:
        guard = db.get(ActivityOperation, edit["operation_id"]).intent["correction_guard"]
        assert (guard == original) == (minutes == 40)
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("transition", ["stop", "switch"])
@pytest.mark.parametrize("before_correction", [False, True])
def test_legacy_merge_preserves_a_corrected_note_until_a_delayed_transition(
    tracking, quick_command, transition, before_correction
):
    work, focus, final = (category(tracking, name) for name in ("work", "focus", "writing"))
    first = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    correction = quick_command(first, "edit", 40, 2)
    corrected = send(tracking, correction)
    fields = {"name": "Break", "note": "Keep this"} if transition == "switch" else {}
    observed = first if before_correction else corrected
    action = "2026-09-10T10:01:30Z" if before_correction else at(10, 4)
    # At 09:25 only a device that saw the corrected start can Stop.
    minute = 58 if before_correction else 25
    delayed = make(observed, transition, 9, minute, device="tablet", action_at=action, **fields)
    saved = send(tracking, note_edit(corrected, "First", action=11))
    latest = note_edit(saved, "Second", action=12, sequence=3)
    send(tracking, latest)
    legacy_merge(tracking, work, focus)
    fresh = tracking.get("/activity").json()
    part, = fresh["coverage"]
    assert part["order"][-1] == latest["operation_id"]
    assert part["start"] == activity_reconciliation.stamp(corrected["current"]["start_at"])
    consolidate(tracking, focus, final)
    after = unrelated_write(tracking, tracking.get("/activity").json())
    assert after["current"]["note"] == "Second"
    assert after["current"]["task_type_id"] == final
    assert after["operation_outcomes"][correction["operation_id"]]["outcome"] == "superseded"
    stale = note_edit(corrected, "Stale", device="laptop")
    assert tracking.post("/activity/commands", json=stale).status_code == 422
    assert tracking.get("/activity").json()["records"] == after["records"]

    # Only a transition before the correction invalidates the corrected start.
    result = send(tracking, delayed)
    row = result["records"][1]
    assert row["start_at"] == observed["current"]["start_at"]
    assert row["end_at"] == f"2026-09-10T09:{minute}:00Z"
    assert row["note"] is None
    assert result["operation_outcomes"][latest["operation_id"]]["outcome"] == "superseded"
    if transition == "switch":
        assert result["current"]["note"] == "Keep this"
    else:
        assert result["current"] is None
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("stopped", [False, True])
def test_legacy_merge_preserves_a_note_between_two_quick_corrections(tracking, quick_command, stopped):
    work, focus = category(tracking, "work"), category(tracking, "focus")
    first = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    earlier = send(tracking, quick_command(first, "edit", 40, 2))
    saved = send(tracking, {**note_edit(earlier, "Keep"), "action_at": at(10, 3)})
    corrected = send(tracking, {**quick_command(saved, "edit", 45, 4), "device_id": "phone", "note": "Keep"})
    if stopped:
        send(tracking, make(corrected, "stop", 9, 58, device="tablet", action_at=at(10, 5)))
    legacy_merge(tracking, work, focus)
    after = unrelated_write(tracking, tracking.get("/activity").json())
    row = after["records"][-1]
    assert row["start_at"] == corrected["current"]["start_at"]
    assert row["note"] == "Keep"
    assert_replay_agrees(tracking)


def test_legacy_merge_keeps_an_independent_pre_upgrade_note_edit(tracking, quick_command):
    work, focus = category(tracking, "work"), category(tracking, "focus")
    first = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    correction = quick_command(first, "edit", 40, 2)
    corrected = send(tracking, correction)
    edit = note_edit(corrected, "Saved before upgrade", legacy=True)
    send(tracking, edit)
    # Older journals stored a complete range edit and no note dependency.
    with Session(get_engine()) as db:
        operation = db.get(ActivityOperation, edit["operation_id"])
        part, = operation.intent["ranges"]
        operation.intent = {"ranges": [{**part, "data": None}, part]}
        operation.envelope = {k: v for k, v in operation.envelope.items() if k != "current_note_only"}
        original = db.get(ActivityOperation, correction["operation_id"]).intent["correction_guard"]
        db.commit()
    legacy_merge(tracking, work, focus)
    after = unrelated_write(tracking, tracking.get("/activity").json())
    assert after["current"]["start_at"] == corrected["current"]["start_at"]
    assert after["current"]["note"] == "Saved before upgrade"
    assert send(tracking, edit)["records"] == after["records"]
    with Session(get_engine()) as db:
        assert db.get(ActivityOperation, correction["operation_id"]).intent["correction_guard"] == original
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("legacy_deletion", [False, True])
def test_legacy_remote_stop_and_task_detachment(tracking, quick_command, legacy_deletion):
    work, focus = category(tracking, "work"), category(tracking, "focus")
    task = tracking.post("/tasks", json={"title": "Write release notes", "task_type_id": work}).json()
    phrase = 'Working on "Write release notes" in a block named "Draft"'
    first = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1, phrase))
    corrected = send(tracking, quick_command(first, "edit", 15, 2, phrase))
    assert corrected["current"]["task_id"] == task["id"]
    send(tracking, make(corrected, "stop", 9, 58, device="phone", action_at=at(10, 3)))
    legacy_merge(tracking, work, focus)
    if legacy_deletion:
        old_deletion(task)
        replace_task({**task, "task_type_id": focus})
    else:
        delete_task(tracking, task)
    after = unrelated_write(tracking, tracking.get("/activity").json())
    row = after["records"][-1]
    assert row["task_id"] is row["task"] is None
    assert row["start_at"] == corrected["current"]["start_at"]
    assert trends(tracking) == {"focus": 780}
    assert_replay_agrees(tracking)


def test_queued_quick_start_and_edit_follow_two_merges(tracking, quick_command):
    work, focus, final = (category(tracking, name) for name in ("work", "focus", "writing"))
    initial = tracking.get("/activity").json()
    start = quick_command(initial, "start", 30, 1)
    # A pending start has only a local Block ID and the original operation as its source.
    local = {**initial, "current": {"id": -1, "start_at": start["effective"]["at"]},
             "provenance": {"-1": start["operation_id"]}}
    edit = quick_command(local, "edit", 40, 2)
    edit.pop("target_id")
    consolidate(tracking, work, focus)
    consolidate(tracking, focus, final)
    started = send(tracking, start)
    corrected = send(tracking, edit)
    assert corrected["current"]["id"] == started["current"]["id"]
    assert corrected["current"]["task_type_id"] == final
    assert corrected["current"]["start_at"] == "2026-09-10T09:20:00Z"
    unrelated_write(tracking, corrected)


@pytest.mark.parametrize("scenario", ["new", "legacy", "legacy_remote_stop"])
def test_merge_keeps_a_superseded_quick_correction_out_of_replay(tracking, quick_command, scenario):
    work, focus = category(tracking, "work"), category(tracking, "focus")
    first = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    earlier = send(tracking, quick_command(first, "edit", 40, 2))
    competing = quick_command(first, "edit", 15, 3)
    competing["device_id"] = "phone"
    assert send(tracking, competing)["acknowledgement"]["outcome"] == "superseded"
    if scenario == "legacy_remote_stop":
        send(tracking, make(earlier, "stop", 9, 58, device="tablet", action_at=at(10, 4)))
    if scenario == "new":
        consolidate(tracking, work, focus)
    else:
        legacy_merge(tracking, work, focus)
    after = unrelated_write(tracking, tracking.get("/activity").json())
    assert after["records"][-1]["start_at"] == earlier["current"]["start_at"]
    assert after["operation_outcomes"][competing["operation_id"]]["outcome"] == "superseded"
