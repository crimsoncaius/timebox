"""A retained conversation can be resumed without reviving old approvals (ADR 0025)."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.time import utc_now
from app.db.session import get_engine
from app.models.assistant import AssistantConversation
from app.models.assistant_change import AssistantChange
from app.models.assistant_domain import AssistantDomainProposal
from app.services import assistant_agent, assistant_domain_proposals, assistant_storage
from tests.test_assistant import decode, isolated_assistant  # noqa: F401
from tests.test_assistant_domain import draft
from tests.test_assistant_planning import stage
from tests.test_assistant_reliability import answer, model, tool_call
from tests.test_task_type_merge import category

CONVERSATIONS = "/assistant/conversations"


def propose(client, monkeypatch, uri, message, tool, args, event):
    scripted = model(tool_call(tool, args), answer("Review the change below."))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted])
    run = str(uuid4())
    frames = decode(client.post(f"{uri}/messages", json={"message": message, "run_id": run}))
    assert frames[-1][0] == "completed", frames
    proposal, = [data for kind, data in frames if kind == event]
    assert client.post(f"{uri}/runs/{run}/ack").status_code == 204
    return proposal["proposal_id"]


@pytest.fixture
def reviews(client, monkeypatch):
    category(client, "Reading")
    key = client.post(CONVERSATIONS, json={
        "capabilities": ["planning_proposal_v1", "domain_proposals_v1"],
    }).json()["conversation_id"]
    uri = f"{CONVERSATIONS}/{key}"
    project = propose(client, monkeypatch, uri, "Create Project Cedar", "propose_planning_change",
                      {"change": {"action": "create_project", "name": "Cedar"}}, "planning_proposal")
    goal = propose(client, monkeypatch, uri, "Set a weekly Reading goal of one hour", "propose_time_goal",
                   {"action": "create", "task_type_path": "Reading", "unit": "week", "target_minutes": 60},
                   "domain_proposal")
    return key, f"/assistant/planning-proposals/{project}", f"/assistant/domain-proposals/{goal}"


@pytest.mark.parametrize("close", ["delete", "replace", "legacy"])
def test_delayed_confirmations_after_resume_cannot_create_project_or_goal(client, reviews, close):
    key, planning, domain = reviews
    uri = f"{CONVERSATIONS}/{key}"
    assert client.get(planning).json()["status"] == client.get(domain).json()["status"] == "pending"
    delayed_project = client.build_request("POST", f"{planning}/confirm")
    delayed_goal = client.build_request("POST", f"{domain}/confirm")

    other = TestClient(client.app)
    if close == "delete":
        assert other.delete(uri).status_code == 204
    elif close == "replace":
        assert other.post(CONVERSATIONS, json={"previous_conversation_id": key}).is_success
    else:
        # Before durable cancellation, a closed conversation had no Planning receipt.
        with Session(get_engine()) as db:
            db.get(AssistantConversation, key).closed_at = utc_now()
            db.commit()

    closed = other.get(uri).json()
    assert closed["closed_at"]
    cancelled = other.get(planning).json()
    dismissed = other.get(domain).json()
    assert cancelled["status"] == "cancelled" and dismissed["status"] == "dismissed"
    if close != "legacy":
        # A projection based on closed_at alone would look correct until resume.
        with Session(get_engine()) as db:
            assert db.get(AssistantChange, cancelled["proposal_id"]).receipt == cancelled
            saved = db.get(AssistantDomainProposal, dismissed["proposal_id"])
            assert saved.status == "dismissed" and saved.decided_at == db.get(AssistantConversation, key).closed_at
    for _ in range(2):
        resumed = other.post(f"{uri}/resume").raise_for_status().json()
        assert resumed["closed_at"] is None
        assert resumed["conversation_id"] == key
        assert resumed["attempts"] == closed["attempts"]
    project_result = client.send(delayed_project).raise_for_status().json()
    goal_result = client.send(delayed_goal)
    assert other.get("/projects").json() == []
    assert other.get("/time-goals").json()["goals"] == []
    assert project_result == other.get(planning).json() == cancelled
    assert closed["attempts"][0]["planning_proposal"]["result"] == cancelled
    assert goal_result.status_code == 409
    assert goal_result.json()["status"] == "dismissed"
    assert other.get(domain).json() == dismissed == closed["attempts"][1]["domain_proposals"][0]
    assert other.get(uri).json()["attempts"] == closed["attempts"]


def test_selecting_open_conversation_keeps_reviews_confirmable_and_close_preserves_receipts(client, reviews):
    key, planning, domain = reviews
    uri = f"{CONVERSATIONS}/{key}"
    # Selecting an already-open conversation does not close its reviews.
    assert client.post(f"{uri}/resume").is_success
    project = client.post(f"{planning}/confirm").raise_for_status().json()
    goal = client.post(f"{domain}/confirm").raise_for_status().json()
    assert project["status"] == goal["status"] == "applied"
    other = stage({"action": "create_project", "name": "Elsewhere"})
    for _ in range(2):
        assert client.delete(uri).status_code == 204
    assert client.post(f"{uri}/resume").is_success
    assert client.post(f"{planning}/confirm").json() == project
    assert client.post(f"{domain}/confirm").json() == goal
    assert [p["name"] for p in client.get("/projects").json()] == ["Cedar"]
    assert [g["id"] for g in client.get("/time-goals").json()["goals"]] == [goal["receipt"]["goal_id"]]
    assert client.get(f"/assistant/planning-proposals/{other['proposal_id']}").json()["status"] == "pending"

    fresh = stage({"action": "create_project", "name": "Aspen"}, key=key)
    fresh_path = f"/assistant/planning-proposals/{fresh['proposal_id']}"
    assert client.get(fresh_path).json()["status"] == "pending"
    dismissed = client.post(f"{fresh_path}/dismiss").json()
    assert dismissed["status"] == "dismissed"
    assert client.delete(uri).status_code == 204
    assert client.post(f"{uri}/resume").is_success
    assert client.post(f"{fresh_path}/confirm").json() == dismissed


def test_legacy_closed_conversation_rejects_domain_confirmation_before_resume(client, reviews):
    key, _, domain = reviews
    with Session(get_engine()) as db:
        db.get(AssistantConversation, key).closed_at = utc_now()
        db.commit()
    response = client.post(f"{domain}/confirm")
    assert response.status_code == 409 and response.json()["status"] == "dismissed"
    assert client.get("/time-goals").json()["goals"] == []


@pytest.mark.parametrize("resume", [False, True])
def test_late_domain_review_cannot_attach_after_close(client, resume):
    key = client.post(CONVERSATIONS).json()["conversation_id"]
    uri, run = f"{CONVERSATIONS}/{key}", str(uuid4())
    assistant_storage.begin(key, run, "Set the reporting time zone", "test")
    args = assistant_domain_proposals.ProposeSettingArgs(setting="reporting_timezone", timezone="Asia/Singapore")
    assert client.delete(uri).status_code == 204
    if resume:
        assistant_storage.capture(run, "", {}, None, "stopped")
        assert client.post(f"{uri}/resume").is_success
    with pytest.raises(ValueError, match="active response"):
        assistant_domain_proposals.propose("setting", args, key, run, utc_now())
    assert client.get(uri).json()["attempts"][0]["domain_proposals"] == []


def test_close_cannot_decide_a_device_local_setting(client):
    review = draft("setting", assistant_domain_proposals.ProposeSettingArgs(setting="focus_keep_awake", enabled=True))
    uri = f"{CONVERSATIONS}/{review['conversation_id']}"
    assert review["applier"] == "device"
    assert client.delete(uri).status_code == 204
    assert client.post(f"{uri}/resume").json()["attempts"][0]["domain_proposals"] == [review]
