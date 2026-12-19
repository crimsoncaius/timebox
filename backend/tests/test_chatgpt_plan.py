import asyncio
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from app.api.routes import chatgpt
from app.core.config import get_settings
from app.services import assistant_chatgpt, assistant_model
from app.services import chatgpt_plan as plan
from app.services.assistant_agent import call_model


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(plan, "DIRECTORY", tmp_path)
    monkeypatch.setattr(get_settings(), "local_chatgpt", True)


def test_connection(monkeypatch):
    auth = parse_qs(urlsplit(plan.start()).query)
    endpoint = auth["redirect_uri"][0]
    assert auth["code_challenge_method"] == ["S256"]
    assert plan.SCOPE in auth["scope"][0]
    assert httpx.get(endpoint, params={"state": "wrong"}).status_code == 400
    assert chatgpt.status()["pending"]

    def success(params, attempt):
        assert params["state"] == attempt["state"]
        return dict(host=attempt["host"], client_id="demo", access_token="secret", refresh_token="private", model="a",
                    models=[{"slug": "a"}, {"slug": "b"}])

    monkeypatch.setattr(plan, "complete", success)
    assert httpx.get(endpoint, params={"state": auth["state"][0]}).status_code == 200
    assert not chatgpt.status()["pending"]
    assert "secret" not in json.dumps(chatgpt.status())
    assert (plan.DIRECTORY / "connection.json").stat().st_mode & 0o077 == 0
    chatgpt.select(chatgpt.Selection(model="b"))
    assert assistant_model.chat_model_ids() == ["b"]
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: httpx.Response(200, request=httpx.Request("POST", a[0])))
    chatgpt.disconnect()
    assert plan.load() == {"host": auth["ext_agent_host_id"][0]}
    with pytest.raises(plan.PlanError):
        plan.access_token()


def test_refresh(monkeypatch):
    plan.save(dict(client_id="test", refresh_token="old", access_token="expired", expires=0, scope=plan.SCOPE))

    def post(url, data, **kwargs):
        assert data["grant_type"] == "refresh_token" and data["refresh_token"] == "old"
        return httpx.Response(200, request=httpx.Request("POST", url), json=dict(
            refresh_token="rotated", access_token="new", expires_in=3600))

    monkeypatch.setattr(httpx, "post", post)
    assert plan.access_token() == "new"
    assert plan.load()["refresh_token"] == "rotated"
    assert plan.load()["expires"] > time.time()


def test_tool_roundtrip_and_limit(monkeypatch):
    model = assistant_model.create_chat_model("test")
    assert isinstance(model, assistant_chatgpt.ChatGPTPlan)
    monkeypatch.setattr(assistant_chatgpt, "access_token", lambda: "test")
    client = httpx.AsyncClient
    requests = []

    def respond(request):
        assert str(request.url) == plan.API + "/responses"
        body = json.loads(request.content)
        requests.append(body)
        assert body["stream"] and not body["store"]
        if len(requests) == 1:
            assert body["input"][0]["role"] == "developer"
            assert body["tools"][0]["type"] == "namespace"
            event = dict(type="response.output_item.done", item=dict(
                type="function_call", call_id="call_1", name="read_tasks", arguments="{}"))
        elif len(requests) == 2:
            assert body["input"][-2]["namespace"] == "timebox"
            assert body["input"][-1] == dict(type="function_call_output", call_id="call_1", output="[]")
            event = dict(type="response.output_text.delta", delta="No tasks.")
        else:
            return httpx.Response(429)
        return httpx.Response(200, text='data: ' + json.dumps(event) + '\n\ndata: {"type":"response.completed"}\n\n')

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(respond)))
    messages = [SystemMessage("Plan"), HumanMessage("My tasks?")]
    bound = model.bind_tools([dict(type="function", function=dict(name="read_tasks", parameters={"type": "object"}))])
    result = asyncio.run(call_model(bound, messages))
    assert result.tool_calls[0]["name"] == "read_tasks"
    messages.extend([result, ToolMessage("[]", tool_call_id="call_1")])
    assert asyncio.run(call_model(bound, messages)).content == "No tasks."
    with pytest.raises(plan.PlanError, match="limit"):
        asyncio.run(call_model(bound, messages))
    assert len(requests) == 3


@pytest.mark.parametrize("ambient", [False, True])
def test_quick_tracking_uses_plan_once(client, monkeypatch, ambient):
    from uuid import uuid4

    from langchain_core.messages import AIMessage
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.db.session import get_engine
    from app.models.assistant import AssistantAttempt
    from app.models.task_type import TaskType
    from app.services import assistant_agent

    plan.save(dict(model="local-plan"))
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    calls = []

    async def respond(models, messages):
        calls.append(models[0].bound.model)
        return AIMessage(content="", tool_calls=[dict(name="TrackingDecision", id="track", args=dict(
            outcome="track", task_type="reading", effective_time=None, question=None))])

    monkeypatch.setattr(assistant_agent, "call_model", respond)
    with Session(get_engine()) as db:
        db.add(TaskType(name="reading"))
        db.commit()

    body = dict(request_id=str(uuid4()), message="Start reading", source="app", ambient_v1=ambient)
    response = client.post("/assistant/quick-tracking", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["action"] == "track"
    assert client.post("/assistant/quick-tracking", json=body).json() == response.json()
    assert calls == ["local-plan"]
    with Session(get_engine()) as db:
        assert db.scalar(select(AssistantAttempt.model)) == "local-plan"
