"""A Time Goal approval is bound to the Task Types shown in its review."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.assistant_domain import AssistantDomainProposal
from app.services import assistant_agent, time_goals
from app.services.assistant_domain_proposals import ProposeTimeGoalArgs
from app.services.assistant_domain_reads import ReadTimeGoalsArgs, read_time_goals
from tests.test_assistant import decode
from tests.test_assistant import isolated_assistant as isolated_assistant
from tests.test_assistant_domain import TODAY, confirm, draft
from tests.test_assistant_reliability import answer, model, tool_call
from tests.test_task_type_merge import category, merge, preview
from tests.test_task_types_api import delete_type
from tests.test_time_goals import goal

REVIEWED_TYPES = [
    ("create", "piano"), ("replace", "piano"), ("replace", "reading"),
    ("change_target", "reading"), ("delete", "reading"),
]


def review(client, action):
    fields = {}
    if action != "create":
        source = goal(client, "reading", start_date=TODAY.isoformat(), target_minutes=60)
        fields["goal_id"] = source["id"]
        assert client.patch(f"/time-goals/{source['id']}/target", json={"target_minutes": 75}).status_code == 204
    if action in ("create", "replace"):
        category(client, "piano")
        fields["task_type_path"] = " Piano "
    if action != "delete":
        fields["target_minutes"] = 45
    return draft("time_goal", ProposeTimeGoalArgs(action=action, **fields))


def types(client):
    return {row["name"]: row["id"] for row in client.get("/task-types").json()}


def assert_stale(client, proposal):
    before = read_time_goals(ReadTimeGoalsArgs())["all_goals"]
    for _ in range(2):
        response = confirm(client, proposal)
        assert response.status_code == 409 and response.json()["status"] == "stale", response.text
    saved = client.get(f"/assistant/domain-proposals/{proposal['proposal_id']}").json()
    assert saved["status"] == saved["receipt"]["outcome"] == "stale"
    assert saved["changes"] == proposal["changes"] and "guards" not in saved
    assert read_time_goals(ReadTimeGoalsArgs())["all_goals"] == before


def test_streamed_review_keeps_the_original_path_after_a_parent_merge(client, monkeypatch):
    original = category(client, "leisure/reading")
    target = category(client, "study")
    scripted = model(tool_call("propose_time_goal", {
        "action": "create", "task_type_path": "Leisure/Reading", "target_minutes": 45,
    }), answer("Confirm below."))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted])
    conversations = "/assistant/conversations"
    key = client.post(conversations).json()["conversation_id"]
    events = decode(client.post(f"{conversations}/{key}/messages", json={
        "message": "Set a 45 minute weekly reading goal.", "run_id": str(uuid4()),
        "capabilities": ["internal_v1", "domain_proposals_v1"],
    }))
    assert events[-1][0] == "completed", events
    proposal, = [data for kind, data in events if kind == "domain_proposal"]
    assert "leisure/reading" in proposal["changes"][0]["summary"] and "guards" not in proposal
    assert merge(client, preview(client, types(client)["leisure"], target)).status_code == 200
    assert types(client)["study/reading"] == original  # The child moved with its ID intact.
    assert_stale(client, proposal)
    restored, = client.get(f"{conversations}/{key}").json()["attempts"][0]["domain_proposals"]
    assert restored["status"] == "stale" and restored["changes"] == proposal["changes"]
    assert client.get("/time-goals").json()["goals"] == []


@pytest.mark.parametrize(("action", "path"), REVIEWED_TYPES)
def test_rename_and_reuse_of_either_reviewed_path_requires_fresh_approval(client, action, path):
    proposal = review(client, action)
    assert path in proposal["changes"][0]["summary"]
    original = types(client)[path]
    assert client.patch(f"/task-types/{original}", json={"name": "boxing/cardio"}).status_code == 200
    assert category(client, path) != original
    assert_stale(client, proposal)


@pytest.mark.parametrize(("action", "path"), REVIEWED_TYPES)
def test_approval_never_follows_merged_types_even_if_the_survivor_has_the_reviewed_path(client, action, path):
    proposal = review(client, action)
    original = types(client)[path]
    middle, survivor = category(client, "boxing"), category(client, "music")
    assert merge(client, preview(client, original, middle)).status_code == 200
    assert merge(client, preview(client, middle, survivor)).status_code == 200
    assert client.patch(f"/task-types/{survivor}", json={"name": path}).status_code == 200
    assert_stale(client, proposal)


@pytest.mark.parametrize("recreate", [False, True])
def test_removed_destination_cannot_be_replaced_by_a_new_type_with_the_same_path(client, recreate):
    proposal = review(client, "replace")
    assert delete_type(client, types(client)["piano"]).status_code == 204
    if recreate:
        category(client, "piano")  # SQLite can also reuse the deleted integer ID.
    assert_stale(client, proposal)


def test_deletion_cannot_remove_a_new_goal_with_the_same_type_and_targets(client):
    proposal = review(client, "delete")
    goal_id = proposal["changes"][0]["goal_id"]
    assert client.delete(f"/time-goals/{goal_id}").status_code == 204
    copied = client.post("/time-goals", json={
        "task_type_id": types(client)["reading"], "start_date": TODAY.isoformat(), "target_minutes": 60,
    }).json()
    assert client.patch(f"/time-goals/{copied['id']}/target", json={"target_minutes": 75}).status_code == 204
    assert_stale(client, proposal)


def test_unrelated_merges_and_merging_into_the_reviewed_destination_allow_one_replacement(client):
    proposal = review(client, "replace")
    piano = types(client)["piano"]
    a, b = category(client, "boxing"), category(client, "cardio")
    assert merge(client, preview(client, a, b)).status_code == 200
    assert merge(client, preview(client, category(client, "music"), piano)).status_code == 200
    applied = confirm(client, proposal).json()
    assert applied["status"] == "applied" and applied["receipt"]["summary"] == proposal["changes"][0]["summary"]
    saved, = client.get("/time-goals").json()["goals"]
    assert (saved["id"], saved["task_type_id"], saved["target_minutes"]) == (applied["receipt"]["goal_id"], piano, 45)
    assert client.patch(f"/task-types/{piano}", json={"name": "instruments"}).status_code == 200
    assert confirm(client, proposal).json() == applied
    assert len(read_time_goals(ReadTimeGoalsArgs())["all_goals"]) == 2


def test_interrupted_replacement_rolls_back_and_checks_the_types_again_on_retry(client, monkeypatch):
    proposal = review(client, "replace")
    before = read_time_goals(ReadTimeGoalsArgs())["all_goals"]
    create = time_goals.create

    def interrupt(*args, **kwargs):
        create(*args, **kwargs)
        raise RuntimeError("after replacement")

    with monkeypatch.context() as patch:
        patch.setattr(time_goals, "create", interrupt)
        with pytest.raises(RuntimeError, match="after replacement"):
            confirm(client, proposal)
    assert client.get(f"/assistant/domain-proposals/{proposal['proposal_id']}").json()["status"] == "pending"
    assert read_time_goals(ReadTimeGoalsArgs())["all_goals"] == before
    assert client.patch(f"/task-types/{types(client)['piano']}", json={"name": "guitar"}).status_code == 200
    assert_stale(client, proposal)


@pytest.mark.parametrize("action", ["create", "replace", "change_target", "delete"])
def test_pending_legacy_review_without_type_guards_fails_closed(client, action):
    proposal = review(client, action)
    with Session(get_engine()) as db:
        row = db.get(AssistantDomainProposal, proposal["proposal_id"])
        legacy = {k: v for k, v in row.guards.items() if k in ("today", "create", "replace", "goal")}
        if "goal" in legacy:
            keys = ("id", "task_type_id", "unit", "interval", "start_date", "end_date", "targets")
            legacy["goal"] = {k: legacy["goal"][k] for k in keys}
        row.guards = legacy
        db.commit()
    assert_stale(client, proposal)
