import json
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.routes import assistant, device_inference
from app.core.config import get_settings
from app.services.device_inference import device


@pytest.fixture
def phone(monkeypatch):
    monkeypatch.setattr(get_settings(), "openai_api_key", "server-key")
    app = FastAPI()
    app.include_router(assistant.router)
    app.add_api_websocket_route("/assistant/device-turn", device_inference.run)
    with TestClient(app) as client:
        yield client


def test_phone_assistant(phone):
    conversation = phone.post("/assistant/conversations", json={}).json()["conversation_id"]
    with phone.websocket_connect("/assistant/device-turn") as ws:
        ws.send_json(dict(model="phone-model", conversation=conversation,
                          body=dict(message="Hello", run_id=str(uuid4()))))
        assert ws.receive_json()["kind"] == "started"
        request = ws.receive_json()
        assert request["kind"] == "infer"
        assert request["payload"]["model"] == "phone-model"
        assert "server-key" not in json.dumps(request)
        ws.send_json(dict(call=request["call"], type="response.output_text.delta", delta="Hi"))
        ws.send_json(dict(call=request["call"], type="response.completed"))
        assert ws.receive_json()["data"]["text"] == "Hi"
        assert ws.receive_json()["kind"] == "completed"
        assert ws.receive_json()["kind"] == "end"
    assert device.get() is None
    assert get_settings().openai_api_key == "server-key"


def test_phone_limit_is_terminal(phone):
    with phone.websocket_connect("/assistant/device-turn") as ws:
        ws.send_json(dict(model="phone", body=dict(message="Stop", ambient_v1=True, source="app",
                                                    request_id=str(uuid4()))))
        request = ws.receive_json()
        assert request["kind"] == "infer"
        ws.send_json(dict(call=request["call"], type="limit"))
        result = ws.receive_json()
        assert result["kind"] == "error"
        assert "limit" in result["message"]


def test_device_turn_requires_account(monkeypatch):
    from app.multi_user import create_app

    monkeypatch.setattr(get_settings(), "supabase_url", "https://example.invalid")
    monkeypatch.setattr(get_settings(), "supabase_publishable_key", "test")
    monkeypatch.setattr("app.multi_user.isolated_database", lambda: True)
    client = TestClient(create_app(review=True))
    with pytest.raises((WebSocketDisconnect, RuntimeError)):
        with client.websocket_connect("/assistant/device-turn"):
            pytest.fail("Anonymous connection accepted")
