from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt
from app.services import assistant_ambient, assistant_storage
from tests.test_assistant import decode
from tests.test_assistant import isolated_assistant as isolated_assistant

PATH = '/assistant/conversations'
DAY = {'page': 'day', 'date': '2026-12-12', 'tasks': [{'id': '35', 'label': 'Write report'}]}


def ambient(client):
    return client.post(PATH, json={'surface': 'ambient', 'capabilities': ['ambient_v1']}).json()['conversation_id']


def submit(client, key, message, **fields):
    return client.post(f'{PATH}/{key}/messages', json={
        'message': message, 'run_id': str(uuid4()), 'screen': DAY, 'capabilities': ['ambient_v1'], **fields,
    })


def test_ambient_is_continuous_and_not_an_internal_history_selection(client):
    previous = client.post(PATH).json()['conversation_id']
    key = ambient(client)
    assert key == ambient(client) != previous
    assert client.get('/assistant/current').json()['id'] == previous
    assert [row['conversation_id'] for row in client.get(PATH).json()['items']] == [previous]
    assert submit(client, previous, 'wrong thread').status_code == 409
    assert submit(client, key, 'wrong surface', capabilities=[]).status_code == 409
    assert submit(client, key, 'not enabled', screen={'page': 'assistant'}).status_code == 422
    assert client.post(PATH, json={'previous_conversation_id': key}).status_code == 409


def test_escalation_moves_one_run_and_not_the_ambient_transcript(client, monkeypatch):
    previous = client.post(PATH).json()['conversation_id']
    key = ambient(client)
    earlier = str(uuid4())
    assistant_storage.begin(key, earlier, 'Private previous turn', 'test')
    assistant_storage.capture(earlier, 'Private answer', {}, None, 'completed')
    assistant_storage.acknowledge(key, earlier)
    seen = []

    async def route(**kwargs):
        yield 'owner', {'page': 'internal'}

    async def generalist(messages, snapshots, **kwargs):
        seen.append(([item.content for item in messages], assistant.task_read_context.get()['conversation_id']))
        assert not snapshots
        yield 'text_delta', {'text': 'Combined answer'}

    monkeypatch.setattr(assistant.assistant_ambient, 'events', route)
    monkeypatch.setattr(assistant, 'agent_events', generalist)
    run = str(uuid4())
    question = 'Compare trends and goals to my plan'
    events = decode(submit(client, key, question, run_id=run, tracking_mode='review_later'))
    assert [kind for kind, data in events] == ['started', 'handoff', 'confirmation_required', 'text_delta', 'completed']
    target = events[1][1]['conversation_id']
    assert target not in (key, previous)
    assert seen[0][1] == target and seen[0][0][-1] == question
    assert 'Write report' in str(seen) and 'Private' not in str(seen)
    assert client.post(f'{PATH}/{target}/runs/{run}/ack').status_code == 204
    assert submit(client, key, question, run_id=run).status_code == 409
    assert len(seen) == 1
    assert client.get(f'{PATH}/{previous}').json()['closed_at'] is None
    assert len(client.get(PATH).json()['items']) == 2
    assert client.get(f'{PATH}/{key}').json()['handoffs'][0]['conversation_id'] == target
    assert client.get(f'{PATH}/{target}').json()['attempts'][0]['acknowledged']
    with Session(get_engine()) as db:
        attempt = db.scalars(select(AssistantAttempt).where(AssistantAttempt.question == question)).one()
        assert attempt.tracking_mode == 'confirm'
        assert 'Private' not in str(attempt.context_inputs)


def test_quick_cannot_reuse_an_unverified_redirect(client):
    response = submit(client, ambient(client), 'Tick Reading', screen={'page': 'quick'}, quick_request_id=str(uuid4()))
    assert response.status_code == 409


def test_explicit_quick_navigation_consumes_one_verified_redirect_without_a_model(client, monkeypatch):
    monkeypatch.setattr(assistant.get_settings(), 'openai_api_key', None)
    monkeypatch.setattr(assistant.get_settings(), 'openrouter_api_key', None)
    key = ambient(client)
    request = str(uuid4())
    message = 'Open Task Types'
    result = client.post('/assistant/quick-tracking', json={
        'request_id': request, 'message': message, 'source': 'tile', 'ambient_v1': True,
    })
    assert result.json()['destination'] == 'task_types'
    fields = {'screen': {'page': 'quick'}, 'quick_request_id': request}
    events = decode(submit(client, key, message, **fields))
    assert [kind for kind, data in events] == ['started', 'navigation', 'completed']
    assert events[1][1]['page'] == 'task_types'
    assert submit(client, key, message, **fields).status_code == 409


@pytest.mark.parametrize('message,page', [('Open Habits', 'habits'), ('Open Settings', 'settings'),
    ('Can you take me to the habits page?', 'habits'),
    ('take me to habits page', 'habits'), ('bring to habits page', 'habits'),
    ('Bring me to the Habits page.', 'habits'),
    ('Open Tasks', 'battle_plan'), ('Open Battle Plan', 'battle_plan'), ('Show me Time Goals', 'goals'), ('Show me tomorrow', 'day'),
    ('Open Trends', 'trends'), ('Open Calendar', 'chronicle'), ('Show me Task Types', 'task_types'),
    ('Go to Change History', 'change_history'), ('Open Recurring Tasks', 'recurring'), ('Open Conversation', 'assistant')])
def test_explicit_navigation_has_no_second_answer(client, monkeypatch, message, page):
    monkeypatch.setattr(assistant.get_settings(), 'openai_api_key', None)
    monkeypatch.setattr(assistant.get_settings(), 'openrouter_api_key', None)
    async def decision(stage, state, questions):
        values = {"stay": "tomorrow" if page == "day" else "route",
                  "destination": "internal" if page == "assistant" else page, "action": "navigate", "day": "none"}
        assert all(values[q] in choices for q, (_, choices) in questions.items())
        return {q: values[q] for q in questions}

    monkeypatch.setattr(assistant.get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(assistant_ambient, "decision", decision)
    screen = {'page': 'settings'} if page == 'habits' else DAY
    events = decode(submit(client, ambient(client), message, screen=screen))
    assert [kind for kind, data in events] == ['started', 'navigation', 'completed']
    assert events[1][1]['page'] == page
    assert not client.get(PATH).json()['items']


def test_relative_navigation_uses_the_reporting_day_not_utc():
    route = assistant_ambient.Route("day", True, "tomorrow")
    assert assistant_ambient.target_for(route, datetime(2026, 12, 12, 17, tzinfo=UTC), 'Asia/Singapore') == {
        'page': 'day', 'date': '2026-12-14',
    }
