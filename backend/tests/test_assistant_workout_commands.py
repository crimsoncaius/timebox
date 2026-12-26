"""The reviewed workout change, its receipt and the saved result must agree."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.assistant_domain import AssistantDomainProposal
from app.schemas.workouts import Command
from app.services import assistant_agent, assistant_reviews
from tests.test_activity_api import command as activity_command
from tests.test_assistant import decode, isolated_assistant  # noqa: F401
from tests.test_assistant_domain import confirm, draft, tool_call
from tests.test_assistant_tracking import scripted
from tests.test_workout_plugin import change, configure, planner, read, track  # noqa: F401


def review(planner, action, **fields):
    return draft(
        "workout", Command(operation_id=uuid4(), revision=read(planner)["revision"], action=action, **fields)
    )


def summaries(proposal):
    return " · ".join(change["summary"] for change in proposal["changes"])


def approve(planner, proposal):
    result = confirm(planner, proposal).raise_for_status().json()
    assert result["status"] == "applied"
    assert confirm(planner, proposal).json() == result
    history = planner.get(f"/assistant/conversations/{proposal['conversation_id']}").raise_for_status().json()
    assert history["attempts"][0]["domain_proposals"] == [result]
    return result["receipt"]["summary"]


@pytest.fixture
def push(planner):
    configure(planner, enabled=True)
    workout = next(iter(change(planner, "start", name="Push", notes="Tempo")["workouts"]))
    change(planner, "add", workout=workout, exercises=["bench", "squat"], notes="Brace")
    for exercise, weight, reps in [("bench", 55, 8), ("squat", 70, 4)]:
        entry = dict(weight=weight, reps=reps, notes="Pause")
        change(planner, "log", workout=workout, exercise=exercise, sets=[entry])
    return workout


def conversation(planner, monkeypatch, action, *, mode="confirm", **fields):
    args = dict(operation_id=str(uuid4()), revision=read(planner)["revision"], action=action, **fields)
    model = scripted(
        tool_call("read_workouts", {}),
        tool_call("record_workout", args),
        AIMessage(content="Here are the workout details.", response_metadata={"finish_reason": "stop"}),
    )
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [model])
    conversation_id = planner.post(
        "/assistant/conversations", json={"capabilities": ["domain_proposals_v1", "tracking_proposal_v1"]}
    ).json()["conversation_id"]
    path = f"/assistant/conversations/{conversation_id}"
    response = planner.post(
        f"{path}/messages",
        json={"message": "Change my workout", "run_id": str(uuid4()), "tracking_mode": mode},
    )
    events = dict(decode(response))
    assert "completed" in events and not model.script
    return events, planner.get(path).raise_for_status().json()["attempts"][0]


@pytest.mark.parametrize("exercise, other", [("bench", "squat"), ("squat", "bench")])
@pytest.mark.parametrize("mode", ["confirm", "review_later"])
def test_conflicting_selectors_never_reach_review_or_live_logging(
    planner, push, monkeypatch, exercise, other, mode
):
    before = read(planner)
    fields = dict(workout=push, exercise=exercise, exercises=[other])
    action = "remove"
    if mode == "review_later":
        action = "log"
        fields["sets"] = [dict(weight=65, reps=7)]
    events, attempt = conversation(planner, monkeypatch, action, mode=mode, **fields)
    assert "domain_proposal" not in events and "tracking_result" not in events
    assert attempt["domain_proposals"] == []
    assert read(planner)["workouts"][push]["exercises"] == before["workouts"][push]["exercises"]
    assert read(planner)["revision"] == before["revision"]


def test_matching_selectors_remove_only_the_reviewed_exercise_and_its_sets(planner, push):
    _, squat = read(planner)["workouts"][push]["exercises"]
    proposal = review(planner, "remove", workout=push, exercise="bench", exercises=["bench"])
    with Session(get_engine()) as db:
        saved = db.get(AssistantDomainProposal, proposal["proposal_id"]).guards["command"]
        assert saved["exercise"] == "bench" and "exercises" not in saved
    for text in [summaries(proposal), approve(planner, proposal)]:
        assert "Barbell bench press" in text and "sets" in text and "notes" in text and "squat" not in text
    assert read(planner)["workouts"][push]["exercises"] == [squat]


def test_review_later_edit_and_undo_then_confirmed_delete_use_the_saved_set(planner, push, monkeypatch):
    bench, squat = read(planner)["workouts"][push]["exercises"]
    (original,) = bench["sets"]
    target = dict(workout=push, exercise="bench", set_id=original["id"], expected_set=original)
    events, attempt = conversation(
        planner, monkeypatch, "edit", mode="review_later", sets=[dict(weight=65, reps=7)], **target
    )
    assert "domain_proposal" not in events
    result = events["tracking_result"]
    assert result["undo_available"] and result["status"] == "recorded"
    assert "Barbell bench press" in result["message"] and "65 kg" in result["message"]
    assert "Clear set notes" in result["message"]
    assert "squat" not in result["message"]
    edited, other = read(planner)["workouts"][push]["exercises"]
    assert other == squat and edited["sets"][0]["reps"] == 7 and not edited["sets"][0]["notes"]
    assert assistant_reviews.undo_run(attempt["run_id"])["status"] == "undone"
    assert read(planner)["workouts"][push]["exercises"] == [bench, squat]

    proposal = review(planner, "delete", **target)
    assert not proposal["live_sets"]
    for text in [summaries(proposal), approve(planner, proposal)]:
        assert "Barbell bench press" in text and "Set 1" in text and "55 kg" in text
    empty, other = read(planner)["workouts"][push]["exercises"]
    assert not empty["sets"] and other == squat


@pytest.mark.parametrize("action", ["log", "edit"])
def test_timed_logs_and_completion_changes_still_need_confirmation(planner, push, monkeypatch, action):
    before = read(planner)
    old = before["workouts"][push]["exercises"][0]["sets"][0]
    if action == "log":
        fields = dict(at=old["completed"], sets=[dict(reps=5)])
    else:
        fields = dict(set_id=old["id"], expected_set=old, sets=[dict(reps=8, done=False)])
    events, _ = conversation(
        planner, monkeypatch, action, mode="review_later", workout=push, exercise="bench", **fields
    )
    proposal = events["domain_proposal"]
    assert not proposal["live_sets"] and "tracking_result" not in events
    assert read(planner)["revision"] == before["revision"]
    message = approve(planner, proposal)
    saved = read(planner)["workouts"][push]["exercises"][0]["sets"]
    if action == "log":
        assert saved[-1]["completed"] == old["completed"] and old["completed"] in message
    else:
        assert not saved[0]["done"] and "incomplete" in message


def test_batch_add_review_preserves_order_and_move_uses_one_exercise(planner, push):
    proposal = review(planner, "add", workout=push, exercises=["plank", "press"])
    for text in [summaries(proposal), approve(planner, proposal)]:
        assert text.index("Plank") < text.index("Dumbbell shoulder press")
    saved = read(planner)["workouts"][push]["exercises"]
    assert [e["id"] for e in saved] == ["bench", "squat", "plank", "press"]
    move = review(planner, "move", workout=push, exercise="press", position=0)
    assert "position 1" in approve(planner, move)
    assert read(planner)["workouts"][push]["exercises"] == [saved[-1], *saved[:-1]]


@pytest.mark.parametrize(
    "action, fields",
    [
        ("add", dict(exercise="plank", exercises=["press"])),
        ("remove", dict(exercises=["bench"])),
        ("move", dict(exercise="bench", exercises=["squat"], position=0)),
        ("log", dict(exercise="bench", sets=[dict(seconds=10)])),
        ("log", dict(exercise="bench", sets=[dict(reps=7)], notes="Not a set note")),
        ("update", dict(exercises=["squat"], notes="")),
        ("update", dict(name="Strength", delete_time=True)),
        ("finish", dict(name="Strength")),
        ("discard", dict(exercise="bench")),
    ],
)
def test_rejects_ignored_fields_and_invalid_targets_before_review(planner, push, action, fields):
    before = read(planner)
    with pytest.raises(ValueError):
        review(planner, action, workout=push, **fields)
    with Session(get_engine()) as db:
        assert not db.query(AssistantDomainProposal).count()
    assert read(planner)["revision"] == before["revision"]


@pytest.mark.parametrize("exercise", [None, "bench"])
@pytest.mark.parametrize("notes", ["", "   \n", "  Slow reps  "])
def test_update_identifies_the_note_and_distinguishes_a_clear_from_a_rename(
    planner, push, monkeypatch, exercise, notes
):
    rename = review(planner, "update", workout=push, name="Strength")
    events, attempt = conversation(
        planner, monkeypatch, "update", workout=push, name="Strength", exercise=exercise, notes=notes
    )
    proposal = events["domain_proposal"]
    assert attempt["domain_proposals"][0]["changes"] == proposal["changes"]
    assert summaries(proposal) != summaries(rename)
    assert "Tempo" not in summaries(proposal) and "Brace" not in summaries(proposal)
    target = "exercise notes for Barbell bench press" if exercise else "workout notes"
    for text in [summaries(proposal), approve(planner, proposal)]:
        assert "Strength" in text and target in text
        if notes.strip():
            assert notes.strip() in text
        else:
            assert "clear" in text.lower()
    saved = read(planner)["workouts"][push]
    assert saved["name"] == "Strength"
    assert saved["notes"] == ("Tempo" if exercise else notes.strip())
    assert saved["exercises"][0]["notes"] == (notes.strip() if exercise else "Brace")
    assert saved["exercises"][1]["notes"] == "Brace"


@pytest.mark.parametrize("fields", [{}, {"notes": None}])
def test_update_without_note_preserves_workout_and_exercise_notes(planner, push, fields):
    proposal = review(planner, "update", workout=push, name="Strength", **fields)
    assert "notes" not in summaries(proposal).lower()
    assert "notes" not in approve(planner, proposal).lower()
    saved = read(planner)["workouts"][push]
    assert saved["name"] == "Strength" and saved["notes"] == "Tempo"
    assert [item["notes"] for item in saved["exercises"]] == ["Brace", "Brace"]


@pytest.mark.parametrize("exercise", [None, "bench"])
def test_clear_can_be_the_only_requested_change(planner, push, exercise):
    proposal = review(planner, "update", workout=push, exercise=exercise, notes="  ")
    assert "Clear" in summaries(proposal) and "Clear" in approve(planner, proposal)
    session = read(planner)["workouts"][push]
    assert session["name"] == "Push"
    assert session["notes"] == ("Tempo" if exercise else "")
    assert session["exercises"][0]["notes"] == ("" if exercise else "Brace")


@pytest.mark.parametrize("switch", [False, True])
@pytest.mark.parametrize("field", ["start", "at"])
def test_backdated_start_uses_one_time_in_review_receipt_and_journal(planner, monkeypatch, switch, field):
    configure(planner, enabled=True)
    at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=40)
    if switch:
        walk = activity_command(
            planner.get("/activity").json(),
            "start",
            name="Walk",
            effective=dict(mode="instant", at=(at - timedelta(hours=1)).isoformat()),
        )
        planner.post("/activity/commands", json=walk).raise_for_status()
    events, _ = conversation(
        planner,
        monkeypatch,
        "start",
        name="Gym",
        expected_current=read(planner)["current"],
        **{field: at.isoformat()},
    )
    proposal = events["domain_proposal"]
    with Session(get_engine()) as db:
        saved = db.get(AssistantDomainProposal, proposal["proposal_id"]).guards["command"]
        assert "start" not in saved and datetime.fromisoformat(saved["at"]) == at
    for text in [summaries(proposal), approve(planner, proposal)]:
        assert at.isoformat() in text and "Gym" in text
        assert ("stop" in text.lower()) == switch
    activity = planner.get("/activity").json()
    assert datetime.fromisoformat(activity["current"]["start_at"]) == at
    if switch:
        assert datetime.fromisoformat(activity["records"][0]["end_at"]) == at
    assert next(iter(read(planner)["workouts"].values()))["start"] == at.isoformat()


def test_omitted_start_switches_at_confirmation(planner):
    configure(planner, enabled=True)
    current = track(planner, "start", name="Walk")["current"]
    proposal = review(planner, "start", name="Gym", expected_current=current["id"])
    before = datetime.now(UTC)
    approve(planner, proposal)
    walk, gym = planner.get("/activity").json()["records"]
    assert walk["end_at"] == gym["start_at"]
    assert before <= datetime.fromisoformat(gym["start_at"]) <= datetime.now(UTC)
    saved = planner.get(f"/assistant/domain-proposals/{proposal['proposal_id']}").json()
    assert datetime.fromisoformat(saved["receipt"]["committed_at"]) == datetime.fromisoformat(gym["start_at"])


def test_idle_start_cannot_silently_turn_into_a_switch(planner):
    configure(planner, enabled=True)
    proposal = review(planner, "start", name="Gym")
    walk = track(planner, "start", name="Walk")["current"]
    assert confirm(planner, proposal).json()["status"] == "stale"
    assert planner.get("/activity").json()["current"] == walk
    assert not read(planner)["workouts"]


def test_same_instant_in_both_start_fields_is_unambiguous(planner):
    configure(planner, enabled=True)
    proposal = review(planner, "start", start="2025-11-10T17:00+08:00", at="2025-11-10T09:00Z")
    message = approve(planner, proposal)
    (saved,) = read(planner)["workouts"].values()
    assert saved["start"] == "2025-11-10T09:00:00+00:00"
    assert summaries(proposal).count(saved["start"]) == message.count(saved["start"]) == 1


@pytest.mark.parametrize(
    "action, fields",
    [
        ("start", dict(start="2025-11-10T09:00Z", at="2025-11-10T09:20Z")),
        ("start", dict(end="2025-11-10T10:00Z")),
        ("start", dict(exercises=["squat"])),
        ("start", dict(exercise="bench")),
        ("historical", dict(exercises=["squat"])),
        ("historical", dict(exercise="bench")),
        ("historical", dict(exercise="bench", exercises=["squat"], sets=[dict(reps=8)])),
    ],
)
def test_unsupported_or_conflicting_fields_cannot_create_a_workout_review(planner, action, fields):
    configure(planner, enabled=True)
    if action == "historical":
        fields = dict(start="2025-11-10T09:00Z", end="2025-11-10T10:00Z", **fields)
    with pytest.raises(ValueError):
        review(planner, action, **fields)
    assert not read(planner)["workouts"]
    with Session(get_engine()) as db:
        assert not db.query(AssistantDomainProposal).count()


def test_historical_sets_review_both_boundaries_and_the_saved_exercise(planner):
    configure(planner, enabled=True)
    proposal = review(
        planner,
        "historical",
        start="2025-11-10T17:00+08:00",
        end="2025-11-10T18:00+08:00",
        exercise="bench",
        sets=[dict(reps=8, weight=55)] * 2,
    )
    message = approve(planner, proposal)
    (session,) = read(planner)["workouts"].values()
    assert session["duration_seconds"] == 3600
    assert session["exercises"][0]["id"] == "bench" and len(session["exercises"][0]["sets"]) == 2
    for text in [summaries(proposal), message]:
        assert session["start"] in text and session["end"] in text and "Barbell bench press" in text
        assert text.count("55 kg") == 2


@pytest.mark.parametrize("action", ["remove", "update", "start"])
def test_old_incompatible_pending_review_requires_a_fresh_proposal(planner, action):
    configure(planner, enabled=True)
    if action == "start":
        proposal = review(planner, action, name="Gym")
        old_fields = dict(at="2025-11-10T09:00:00Z")
    else:
        workout = next(iter(change(planner, "start", name="Push", notes="Tempo")["workouts"]))
        change(planner, "add", workout=workout, exercises=["bench", "squat"])
        args = dict(exercise="squat") if action == "remove" else dict(name="Strength")
        proposal = review(planner, action, workout=workout, **args)
        old_fields = dict(exercise="bench", exercises=["squat"]) if action == "remove" else dict(notes="")
    before = read(planner)
    with Session(get_engine()) as db:
        row = db.get(AssistantDomainProposal, proposal["proposal_id"])
        row.guards = {
            "command": row.guards["command"] | old_fields,
            **{key: row.guards[key] for key in ("previous", "added", "activity")},
        }
        db.commit()
        assert old_fields.items() <= row.guards["command"].items()
    for _ in range(2):
        refused = confirm(planner, proposal)
        assert refused.status_code == 409 and refused.json()["status"] == "stale"
    assert read(planner)["revision"] == before["revision"]
    assert read(planner)["current"] == before["current"]


def test_old_committed_receipt_replays_without_reinterpreting_its_command(planner, push):
    proposal = review(planner, "update", workout=push, name="Strength")
    result = confirm(planner, proposal).raise_for_status().json()
    with Session(get_engine()) as db:
        row = db.get(AssistantDomainProposal, proposal["proposal_id"])
        row.guards = {"command": row.guards["command"] | {"notes": ""}}
        db.commit()
    assert confirm(planner, proposal).json() == result
    assert read(planner)["workouts"][push]["notes"] == "Tempo"
