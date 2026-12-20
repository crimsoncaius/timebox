"""Only app.ai reads AI provider credentials or reaches AI providers (ADR 0038)."""
import asyncio
import re
from pathlib import Path

import pytest

from app.ai import chat, providers
from app.ai.device import DeviceInference, device
from app.core.config import get_settings

APP = Path(__file__).resolve().parents[1] / "app"
FORBIDDEN = re.compile(
    r"\b(openai_api_key|openrouter_api_key|subq_api_key|jev_api_key|local_chatgpt)\b"
    r"|langchain_openrouter|api\.openai\.com|auth\.openai\.com|openrouter\.ai|api\.subq\.ai"
)


def test_only_app_ai_reaches_ai_providers():
    allowed = {APP / "core" / "config.py"}
    offenders = [
        f"{path.relative_to(APP)}:{number}: {line.strip()}"
        for path in sorted(APP.rglob("*.py"))
        if path not in allowed and path.relative_to(APP).parts[0] != "ai"
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if FORBIDDEN.search(line)
    ]
    assert not offenders, "Use app.ai instead:\n" + "\n".join(offenders)


@pytest.fixture
def server(monkeypatch):
    settings = get_settings()
    for name, value in {"local_chatgpt": False, "openai_api_key": "server-key", "openrouter_api_key": "fallback-key",
                        "subq_api_key": "routing-key"}.items():
        monkeypatch.setattr(settings, name, value)
    return settings


def test_phone_turn_replaces_only_conversational_providers(server):
    assert providers.chat_provider() == "openai"
    assert providers.turn_structured_ready()
    token = device.set(DeviceInference(None, "phone-model"))
    try:
        assert providers.chat_provider() == "phone" and providers.uses_chatgpt_plan()
        assert chat.chat_model_ids() == ["phone-model"]
        assert providers.chat_ready()
        assert not providers.turn_structured_ready()
        # SubQ routing and background Task Type inference keep the server's credentials.
        assert providers.decisions_ready() and providers.background_structured_ready()
        assert server.openai_api_key == "server-key"
    finally:
        device.reset(token)


@pytest.mark.parametrize("configured, provider, ready", [
    ({"local_chatgpt": True, "openai_api_key": None, "openrouter_api_key": None}, "chatgpt_plan", True),
    ({"openai_api_key": "key"}, "openai", True),
    ({"openai_api_key": None, "openrouter_api_key": "key"}, "openrouter", True),
    ({"openai_api_key": None, "openrouter_api_key": None}, "openrouter", False),
])
def test_chat_provider_precedence(server, monkeypatch, configured, provider, ready):
    for name, value in configured.items():
        monkeypatch.setattr(server, name, value)
    assert (providers.chat_provider(), providers.chat_ready()) == (provider, ready)


def test_local_plan_refuses_server_chat_keys(server, monkeypatch):
    monkeypatch.setattr(server, "local_chatgpt", True)
    with pytest.raises(RuntimeError, match="Unset OPENAI_API_KEY and OPENROUTER_API_KEY"):
        providers.check_configuration()


def test_credentials_stay_out_of_settings_repr(server):
    assert not {"server-key", "fallback-key", "routing-key"} & set(re.findall(r"[\w-]+", repr(server)))


@pytest.mark.parametrize("answer, accepted", [
    ({"type": "choice", "choice": "a", "confidence": 0.9}, ("a", 0.9)),
    ({"type": "choice", "choice": "a", "confidence": 1}, ("a", 1.0)),
    ({"type": "choice", "choice": "z", "confidence": 0.9}, None),
    ({"type": "choice", "choice": "a", "confidence": True}, None),
    ({"type": "choice", "choice": "a", "confidence": float("nan")}, None),
    ({"type": "choice", "choice": "a", "confidence": 1.1}, None),
    ({"type": "choice", "choice": "a"}, None),
    ({"type": "text", "choice": "a", "confidence": 0.9}, None),
    ({"type": "choice", "choice": ["a"], "confidence": 0.9}, None),
])
def test_every_decision_caller_gets_the_same_answer_check(monkeypatch, answer, accepted):
    from app.ai import decisions

    async def send(body, timeout):
        assert body["questions"]["q"] == {"type": "choice", "instructions": "Pick", "criteria": {"a": "A", "b": "B"}}
        return {"answers": {"q": answer}}

    monkeypatch.setattr(decisions, "send", send)
    result = asyncio.run(decisions.choose({}, {"q": ("Pick", {"a": "A", "b": "B"})}, timeout=1, stage="test"))["q"]
    assert (result and (result.choice, result.confidence)) == accepted


@pytest.mark.parametrize("data", [None, {}, {"answers": {}}, {"answers": {"q": None}}])
def test_malformed_decision_response_is_unavailable(monkeypatch, data):
    from app.ai import decisions

    async def send(body, timeout):
        return data

    monkeypatch.setattr(decisions, "send", send)
    with pytest.raises(providers.ProviderUnavailable):
        asyncio.run(decisions.choose({}, {"q": ("Pick", {"a": "A"})}, timeout=1, stage="test"))
