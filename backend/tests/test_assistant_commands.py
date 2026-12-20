import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.models.activity import ActivityState
from app.services import assistant_commands, assistant_storage
from app.services import assistant_domain_proposals as domain

NOW = datetime(2026, 12, 12, 1, tzinfo=UTC)
DAY = NOW.date().isoformat()
YESTERDAY = (NOW.date() - timedelta(days=1)).isoformat()


def turn(message, screen, *, conversation=None, history=(), now=NOW):
    if conversation is None:
        conversation = str(uuid4())
        assistant_storage.create(conversation, [])
    run = str(uuid4())
    assistant_storage.begin(conversation, run, message, "test")
    result = asyncio.run(assistant_commands.decide(
        message=message, screen=screen, conversation_id=conversation, run_id=run, now=now, history=list(history),
    ))
    assistant_storage.capture(run, (result or {}).get("text", ""), {}, None, "completed")
    return conversation, result


@pytest.fixture
def providers(monkeypatch):
    monkeypatch.setattr(get_settings(), "subq_api_key", "test-subq")
    monkeypatch.setattr(get_settings(), "openai_api_key", "test-openai")
    responses = []
    calls = []

    def respond(request):
        calls.append((str(request.url), json.loads(request.content)))
        payload = responses.pop(0)
        if isinstance(payload, int):
            return httpx.Response(payload)
        if request.url.host == "api.subq.ai":
            choice, confidence = payload
            return httpx.Response(200, json={
                "answers": {"action": {"type": "choice", "choice": choice, "confidence": confidence}},
            })
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]})

    original_client = httpx.AsyncClient

    def transport(*args, **kwargs):
        return original_client(*args, **kwargs, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(httpx, "AsyncClient", transport)
    return responses, calls


@pytest.fixture
def reading(client):
    response = client.post("/recurring-templates", json={
        "title": "Reading", "mode": "scheduled", "frequency": "daily", "interval": 1,
        "start_date": YESTERDAY, "confirm_backfill": True, "track_as_habit": True,
    })
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def shown(*ids, day=DAY):
    return {"page": "habits", "date": day, "habits": [
        {"id": key, "label": "Reading"} for key in ids
    ]}


def navigation(page="day", day=None):
    return {"page": page, "date": day}


def decision(*ticks, navigate=None, action="execute"):
    return {"action": action, "navigation": navigate, "ticks": [
        {"habit": key, "date": day, "count": 1, "action": "tick"} for key, day in ticks
    ]}


def test_snap_navigation_uses_reporting_timezone(providers):
    responses, calls = providers
    responses.append(("yesterday", 0.92))
    with Session(get_engine()) as db:
        db.add(ActivityState(id=1, enabled=False, reporting_timezone="Asia/Singapore"))
        db.commit()
    now = datetime(2026, 12, 11, 17, tzinfo=UTC)
    _, result = turn("Take me to yesterday's Day.", {"page": "habits"}, now=now)
    assert result == {"navigation": navigation(day=YESTERDAY)}
    assert len(calls) == 1 and calls[0][0] == "https://api.subq.ai/v1/systemone"


@pytest.mark.parametrize("snap_response", [("yesterday", 0.79), ("invented", 1), 503])
def test_uncertain_or_unavailable_snap_escalates_to_direct_terra(providers, snap_response):
    responses, calls = providers
    responses.extend([snap_response, decision(navigate=navigation("habits"))])
    _, result = turn("Open Habits.", {"page": "day"})
    assert result == {"navigation": {"page": "habits"}}
    assert [url for url, _ in calls] == [
        "https://api.subq.ai/v1/systemone", "https://api.openai.com/v1/chat/completions",
    ]
    assert calls[-1][1]["model"] == "gpt-6.1-terra"


def test_complex_tick_navigates_and_waits_for_confirmation(providers, reading):
    responses, calls = providers
    responses.append(decision((reading, YESTERDAY), navigate=navigation(day=YESTERDAY)))
    _, result = turn("Tick Reading for the displayed date and open yesterday's Day.", shown(reading, day=YESTERDAY))
    assert len(calls) == 1 and calls[0][0] == "https://api.openai.com/v1/chat/completions"
    context = json.loads(calls[0][1]["messages"][1]["content"])
    assert context["habits"][reading]["cells"][YESTERDAY]["state"] == "missed"
    assert result["navigation"] == navigation(day=YESTERDAY)
    proposal = result["proposal"]
    assert proposal["changes"][0]["date"] == YESTERDAY
    assert domain.get(proposal["proposal_id"])["status"] == "pending"
    assert domain.confirm(proposal["proposal_id"], now=NOW)["status"] == "applied"
    responses.append(decision((reading, YESTERDAY)))
    _, result = turn("Tick Reading for yesterday, please.", shown(reading))
    assert result == {"text": "Reading is already Met on Fri 11 Dec."}


def test_model_cannot_tick_a_habit_outside_the_captured_screen(providers, reading):
    responses, _ = providers
    responses.append(decision((str(int(reading) + 1), DAY)))
    _, result = turn("Tick both of those.", shown(reading))
    assert result is None


def test_snap_tick_defaults_to_the_captured_habits_date(providers, reading):
    responses, calls = providers
    responses.append((f"tick_{reading}_{YESTERDAY}", 0.98))
    _, result = turn("Tick Reading.", shown(reading, day=YESTERDAY))
    assert result["proposal"]["changes"][0]["date"] == YESTERDAY
    options = calls[0][1]["questions"]["action"]["criteria"]
    assert f"tick_{reading}_{DAY}" not in options


def test_combined_command_falls_back_if_terra_returns_only_the_destination(providers, reading):
    responses, _ = providers
    responses.append(decision(navigate=navigation(day=YESTERDAY)))
    _, result = turn("Tick Reading and open yesterday's Day.", shown(reading))
    assert result is None


def test_cancel_and_correction_require_a_pending_review_in_this_conversation(providers, reading):
    responses, _ = providers
    responses.append((f"tick_{reading}_{DAY}", 0.96))
    conversation, first = turn("Tick Reading.", shown(reading))
    proposal = first["proposal"]
    _, result = turn("Cancel that.", shown(reading))
    assert result is None
    assert domain.get(proposal["proposal_id"])["status"] == "pending"

    responses.append(decision((reading, "2027-01-01"), action="replace"))
    _, result = turn("Actually yesterday.", shown(reading), conversation=conversation)
    assert result is None
    assert domain.get(proposal["proposal_id"])["status"] == "pending"

    responses.append(decision((reading, YESTERDAY), action="replace"))
    _, result = turn("Actually yesterday.", shown(reading), conversation=conversation)
    replacement = result["proposal"]
    assert replacement["changes"][0]["date"] == YESTERDAY
    assert domain.get(proposal["proposal_id"])["status"] == "dismissed"
    _, result = turn("Cancel that.", shown(reading), conversation=conversation)
    assert result == {"text": "Habit review dismissed.", "dismissed_proposal_id": replacement["proposal_id"]}
    assert domain.get(replacement["proposal_id"])["status"] == "dismissed"


def test_undo_creates_another_review_for_a_confirmed_tick(providers, reading):
    responses, _ = providers
    responses.append((f"tick_{reading}_{DAY}", 0.95))
    conversation, result = turn("Tick Reading.", shown(reading))
    proposal = result["proposal"]
    _, result = turn("Undo my last habit tick.", shown(reading), conversation=conversation)
    assert result is None

    domain.confirm(proposal["proposal_id"], now=NOW)
    _, recalled = turn("What did I just tick?", {"page": "assistant"}, conversation=conversation)
    assert recalled == {"text": f"The last confirmed Habit review ticked Reading on {DAY}."}
    _, result = turn("Undo my last habit tick.", shown(reading), conversation=conversation)
    undo = result["proposal"]
    assert undo["status"] == "pending"
    assert undo["changes"][0]["action"] == "untick"
    assert undo["changes"][0]["before"]["state"] == "met"
    assert domain.confirm(undo["proposal_id"], now=NOW + timedelta(seconds=1))["status"] == "applied"


def test_missing_keys_leave_the_command_to_the_full_assistant(monkeypatch):
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    monkeypatch.setattr(get_settings(), "openai_api_key", None)
    _, result = turn("Open Habits.", {"page": "day"})
    assert result is None


def test_cancel_with_another_tracking_review_preserves_habit(providers, reading):
    providers[0].append((f"tick_{reading}_{DAY}", 0.96))
    conversation, first = turn("Tick Reading.", shown(reading))
    run = str(uuid4())
    assistant_storage.begin(conversation, run, "Track work", "test")
    assistant_storage.capture(run, "Review", {}, None, "completed",
                              proposal={"expires_at": (NOW + timedelta(minutes=10)).isoformat()})
    _, result = turn("Cancel that.", shown(reading), conversation=conversation)
    assert result is None
    assert domain.get(first["proposal"]["proposal_id"])["status"] == "pending"


def test_voice_navigation_stream_on_existing_chat(client, providers):
    key = client.post('/assistant/current').json()['id']
    path = f'/assistant/conversations/{key}'
    run = str(uuid4())
    providers[0].append(('habits', 0.99))
    response = client.post(path + '/messages', json={
        'message': 'Open Habits', 'run_id': run, 'input_mode': 'voice', 'screen': {'page': 'day'},
        'capabilities': ['domain_proposals_v1', 'planning_proposal_v1'],
    })
    assert response.status_code == 200
    assert response.text.index('event: navigation') < response.text.index('event: completed')
    assert client.post(f'{path}/runs/{run}/ack').is_success
    saved = client.get(path).json()
    assert saved['attempts'][0]['acknowledged']
    assert 'planning_proposal_v1' in saved['capabilities']
