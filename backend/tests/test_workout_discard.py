"""An Assistant discard can remove only the Actual Blocks it reviewed."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.assistant_domain import AssistantDomainProposal
from app.schemas.workouts import Command
from tests.test_activity_api import command
from tests.test_assistant_domain import confirm, draft
from tests.test_workout_plugin import change, configure, planner, read  # noqa: F401


def history(planner, count=2):
    configure(planner, enabled=True)
    workout = None
    for start, end in [("09:00", "09:30"), ("13:00", "13:20"), ("17:00", "17:30")][:count]:
        saved = change(
            planner, "historical", name="Push", start=f"2025-11-10T{start}Z", end=f"2025-11-10T{end}Z"
        )
        added = next(key for key in saved["workouts"] if key != workout)
        if workout is None:
            workout = added
        else:
            change(planner, "merge", workout=workout, other=added)
    return workout


def review(planner, workout, *, delete_time=True):
    return draft(
        "workout",
        Command(
            action="discard",
            operation_id=uuid4(),
            revision=read(planner)["revision"],
            workout=workout,
            delete_time=delete_time,
        ),
    )


def correct(planner, index=0, *, kind="edit", start=None, end=None, **fields):
    snapshot = planner.get("/activity").raise_for_status().json()
    target = snapshot["records"][index]
    edit = command(
        snapshot,
        kind,
        device=str(uuid4()),
        target_id=target["id"],
        effective=dict(mode="range", at=start or target["start_at"], end=end or target["end_at"]),
        **fields,
    )
    result = planner.post("/activity/commands", json=edit).raise_for_status().json()
    assert result["acknowledgement"]["outcome"] == "applied"
    return result


def test_moved_first_interval_survives_until_fresh_approval(planner):
    workout = history(planner)
    old = review(planner, workout)
    saved = correct(planner, start="2025-11-09T09:00Z", end="2025-11-09T10:30Z", note="New note")
    assert saved["records"][0]["note"] == "New note"
    for _ in range(2):
        refused = confirm(planner, old)
        assert refused.status_code == 409 and refused.json()["status"] == "stale"
    result = planner.get(f"/assistant/domain-proposals/{old['proposal_id']}").raise_for_status().json()
    assert result["status"] == result["receipt"]["outcome"] == "stale"
    assert planner.get("/activity").json()["records"] == saved["records"]
    for day, seconds in [("2025-11-09", 5400), ("2025-11-10", 1200)]:
        assert planner.get(f"/trends?period=day&anchor={day}").json()["duration_seconds"] == seconds

    fresh = review(planner, workout)
    assert "2025-11-09" in fresh["changes"][0]["summary"] and "New note" not in str(fresh)
    with Session(get_engine()) as db:
        assert "New note" not in str(db.get(AssistantDomainProposal, fresh["proposal_id"]).guards)
    applied = confirm(planner, fresh).raise_for_status().json()
    assert applied["status"] == "applied" and "New note" not in str(applied)
    assert confirm(planner, fresh).json() == applied
    assert not read(planner)["workouts"] and not planner.get("/activity").json()["records"]


@pytest.mark.parametrize(
    "count, index, edit",
    [
        (1, 0, dict(end="2025-11-10T10:30Z")),
        (2, 0, dict(end="2025-11-10T10:30Z")),
        (3, 1, dict(kind="delete")),
        (3, 0, dict(name="Corrected name")),
        (3, 1, dict(start="2025-11-10T14:00Z", end="2025-11-10T14:20Z")),
        (3, 1, dict(note="Middle note")),
        (3, 2, dict(note="Last note")),
    ],
)
def test_discard_rechecks_membership_ranges_and_content(planner, count, index, edit):
    workout = history(planner, count)
    proposal = review(planner, workout)
    corrected = correct(planner, index, **edit)
    before = read(planner)
    response = confirm(planner, proposal)
    assert response.status_code == 409 and response.json()["status"] == "stale"
    assert read(planner) == before
    after = planner.get("/activity").json()
    assert after["cursor"] == corrected["cursor"] and after["records"] == corrected["records"]


@pytest.mark.parametrize(
    "field, path, body",
    [
        ("task_id", "/tasks", {"title": "Train"}),
        ("task_type_id", "/task-types", {"name": "exercise/gym/studio"}),
    ],
)
def test_discard_rechecks_links_even_when_the_workout_summary_is_identical(planner, field, path, body):
    workout = history(planner)
    linked = planner.post(path, json=body).raise_for_status().json()
    before = read(planner)["workouts"][workout]
    proposal = review(planner, workout)
    corrected = correct(planner, **{field: linked["id"]})
    assert read(planner)["workouts"][workout] == before
    assert confirm(planner, proposal).json()["status"] == "stale"
    assert planner.get("/activity").json()["records"] == corrected["records"]


def test_old_pending_discard_without_recording_guard_needs_new_review(planner):
    workout = history(planner)
    proposal = review(planner, workout)
    with Session(get_engine()) as db:
        row = db.get(AssistantDomainProposal, proposal["proposal_id"])
        row.guards = {key: row.guards[key] for key in ("command", "previous", "added", "activity")}
        db.commit()
    assert confirm(planner, proposal).json()["status"] == "stale"
    assert len(read(planner)["workouts"][workout]["intervals"]) == 2


def test_keep_time_preserves_corrections(planner):
    workout = history(planner)
    proposal = review(planner, workout, delete_time=False)
    saved = correct(planner, end="2025-11-10T10:30Z", note="Keep me")
    assert confirm(planner, proposal).json()["status"] == "applied"
    assert not read(planner)["workouts"]
    assert planner.get("/activity").json()["records"] == saved["records"]


def test_stale_discard_does_not_stop_the_running_workout(planner):
    configure(planner, enabled=True)
    workout = next(iter(change(planner, "start", name="Push")["workouts"]))
    proposal = review(planner, workout)
    saved = correct(planner, note="New note")
    assert confirm(planner, proposal).json()["status"] == "stale"
    assert planner.get("/activity").json()["current"] == saved["current"]
    assert confirm(planner, review(planner, workout)).json()["status"] == "applied"
    assert not planner.get("/activity").json()["records"]


def test_discard_allows_reverted_correction_and_unrelated_activity(planner):
    workout = history(planner)
    proposal = review(planner, workout)
    correct(planner, note="Temporary")
    snapshot = correct(planner, clear_fields=["note"])
    other = command(
        snapshot,
        "add",
        name="Walk",
        effective=dict(mode="range", at="2025-11-10T11:00Z", end="2025-11-10T11:30Z"),
    )
    planner.post("/activity/commands", json=other).raise_for_status()
    assert confirm(planner, proposal).json()["status"] == "applied"
    assert [b["name"] for b in planner.get("/activity").json()["records"]] == ["Walk"]


def test_explicit_retry_after_day_correction_can_delete_reviewed_interval(planner):
    workout = history(planner, count=1)
    original = planner.get("/activity").json()
    discard = dict(action="discard", delete_time=True, workout=workout, operation_id=str(uuid4()),
                   at=original["server_at"], revision=read(planner)["revision"])
    saved = correct(planner, end="2025-11-10T10:30Z", note="Changed in Day")
    assert planner.post("/activity/workouts", json=discard).status_code == 409
    assert planner.get("/activity").json()["records"] == saved["records"]
    assert read(planner)["workouts"][workout]["duration_seconds"] == 5400
    discard["at"] = planner.get("/activity").json()["server_at"]
    for _ in range(2):
        planner.post("/activity/workouts", json=discard).raise_for_status()
    assert not read(planner)["workouts"]
    assert not planner.get("/activity").json()["records"]
