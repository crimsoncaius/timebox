from uuid import uuid4

import pytest

from app.services import assistant_agent, assistant_storage
from tests.test_ambient_conversations import DAY, PATH, ambient, submit
from tests.test_assistant import decode
from tests.test_assistant import isolated_assistant as isolated_assistant
from tests.test_assistant_reliability import answer, model, tool_call

QUESTION = {"prompt": "Which workout?", "kind": "single", "options": ["Run", "Gym"], "recommended": "Run"}


@pytest.mark.parametrize("is_ambient", [False, True])
def test_question_survives_reload_and_reply_is_scoped(client, monkeypatch, is_ambient):
    scripted = model(tool_call("ask_user", QUESTION, content="Draft"), answer("Gym selected."))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted])
    key = ambient(client) if is_ambient else client.post(PATH).json()["conversation_id"]
    caps = ["questions_v1", "ambient_v1" if is_ambient else "internal_v1", "answer_reset_v1"]
    run = str(uuid4())
    events = decode(submit(client, key, "Move my workout", run_id=run, capabilities=caps))
    assert events[-1][0] == "completed", events
    assert events[-2][1]["ask_user"] == QUESTION
    assert client.get(f"{PATH}/{key}").json()["attempts"][-1]["ask_user"] == QUESTION
    client.post(f"{PATH}/{key}/runs/{run}/ack").raise_for_status()
    assert submit(client, key, "Gym", reply_to=str(uuid4()), capabilities=caps).status_code == 409
    reply = decode(submit(client, key, "Gym", reply_to=run, screen={"page": "habits"}, capabilities=caps))
    assert reply[-1][0] == "completed", reply
    assert reply[-2][1]["text"] == "Gym selected."
    assert submit(client, key, "Gym", reply_to=run, capabilities=caps).status_code == 409


@pytest.mark.parametrize("status", ["interrupted", "stopped"])
def test_ambient_question_is_retryable_only_after_a_live_handoff_fails(client, monkeypatch, status):
    scripted = model(tool_call("ask_user", QUESTION), answer("Gym selected."))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted])
    key = ambient(client)
    caps = ["questions_v1", "ambient_v1"]
    run, handoff = str(uuid4()), str(uuid4())
    events = decode(submit(client, key, "Move my workout", run_id=run, capabilities=caps))
    assert events[-2][1]["ask_user"] == QUESTION
    client.post(f"{PATH}/{key}/runs/{run}/ack").raise_for_status()

    # A different worker now owns the reply, under the new Internal conversation.
    assistant_storage.begin(key, handoff, "Compare with goals", "test", owner="other", screen=DAY, reply_to=run)
    assistant_storage.select_owner(key, handoff, "other", "internal", {})
    assert submit(client, key, "Gym", reply_to=run, capabilities=caps).status_code == 409
    assistant_storage.capture(handoff, "", {}, None, status)
    retry = decode(submit(client, key, "Gym", reply_to=run, capabilities=caps).raise_for_status())
    assert retry[-1][0] == "completed" and retry[-2][1]["text"] == "Gym selected."


def test_invalid_question_cannot_publish_or_mix_with_read(client, monkeypatch):
    mixed = tool_call("ask_user", QUESTION)
    mixed.tool_calls.extend(tool_call("read_activity", {}, 1).tool_calls)
    scripted = model(mixed, tool_call("ask_user", {**QUESTION, "options": ["Run", "run"]}), answer("Try again."))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted])
    key = client.post(PATH).json()["conversation_id"]
    events = decode(submit(client, key, "Move it", capabilities=["questions_v1", "internal_v1"], screen=DAY))
    assert [kind for kind, _ in events] == ["started", "text_delta", "completed"]
    assert events[1][1]["text"] == "Try again."


@pytest.mark.parametrize("is_ambient", [False, True])
def test_cancellation_never_calls_model_or_runs_tracking(client, monkeypatch, is_ambient):
    scripted = model(tool_call("ask_user", QUESTION))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted])
    key = ambient(client) if is_ambient else client.post(PATH).json()["conversation_id"]
    caps = ["questions_v1", "ambient_v1" if is_ambient else "internal_v1"]
    run = str(uuid4())
    assert decode(submit(client, key, "Track workout", run_id=run, capabilities=caps))[-1][0] == "completed"
    client.post(f"{PATH}/{key}/runs/{run}/ack").raise_for_status()
    assert submit(client, key, "Run", tracking_mode="review_later", reply_to=run, capabilities=caps).status_code == 422
    events = decode(submit(client, key, "Cancel request", reply_to=run, capabilities=caps))
    assert events[-1][0] == "completed", events
    assert events[-2][1]["text"] == "Request cancelled."


def test_only_day_range_schema_accepts_a_valid_draft():
    from app.services.assistant_questions import DayQuestion, Question

    draft = dict(name="Gym", date="2026-12-20", start_minute=540, end_minute=600)
    question = dict(kind="time_range", prompt="When should Gym start?", draft=draft)
    with pytest.raises(ValueError):
        Question.model_validate(question)
    assert DayQuestion.model_validate(question).model_dump(mode="json")["draft"] == draft
    for invalid in (None, dict(draft, end_minute=540), dict(draft, start_minute=-1),
                    dict(draft, end_minute=1441), dict(draft, date="2026-02-30")):
        with pytest.raises(ValueError):
            DayQuestion.model_validate(dict(question, draft=invalid))
    with pytest.raises(ValueError):
        DayQuestion.model_validate(dict(question, options=["10 am", "11 am"]))
