import base64
import io
import wave

import httpx
import pytest

from app.core.config import get_settings
from app.services import voice_transcription as voice

PATH = "/assistant/transcribe"
HEADERS = {"X-API-Key": "device"}
RECORDING = {"pcm": "AQIDBA==", "hints": ["Timebox", "Weekly Wrap"]}


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(get_settings(), "api_key", "device")
    monkeypatch.setattr(get_settings(), "openrouter_api_key", "provider")

    async def unexpected(*args, **kwargs):
        pytest.fail("Unexpected paid request")

    monkeypatch.setattr(httpx.AsyncClient, "post", unexpected)


def test_auth_and_configuration(client, monkeypatch):
    assert client.post(PATH, json=RECORDING).status_code == 401
    monkeypatch.setattr(get_settings(), "api_key", None)
    assert client.post(PATH, json=RECORDING).status_code == 503
    monkeypatch.setattr(get_settings(), "api_key", "device")
    monkeypatch.setattr(get_settings(), "openrouter_api_key", None)
    assert client.post(PATH, headers=HEADERS, json=RECORDING).status_code == 503


@pytest.mark.parametrize("invalid", [{"pcm": "private"}, {"pcm": "AQ=="}, {"pcm": ""}, {"hints": ["private\n"]},
                                     {"hints": ["private"] * 41}, {"hints": ["private" * 10]}, {"model": "private"}])
def test_bad_recording_never_echoed_or_forwarded(client, invalid):
    response = client.post(PATH, headers=HEADERS, json=RECORDING | invalid)
    assert response.status_code == 400 and "private" not in response.text


def test_bounded_body(client):
    assert client.post(PATH, headers=HEADERS, content=b"x" * (voice.MAX_BODY + 1)).status_code == 413


def test_transcription_contract(client, monkeypatch):
    async def post(self, url, json, headers):
        assert url == "https://openrouter.ai/api/v1/audio/transcriptions"
        assert headers == {"Authorization": "Bearer provider"}
        assert json["model"] == "microsoft/mai-transcribe-2.5"
        assert json["provider"] == {"data_collection": "deny"}
        assert json["keyterms"] == RECORDING["hints"]
        assert json["input_audio"]["format"] == "wav"
        with wave.open(io.BytesIO(base64.b64decode(json["input_audio"]["data"]))) as audio:
            assert audio.getparams()[:4] == (1, 2, 16000, 2)
            assert audio.readframes(2) == bytes([1, 2, 3, 4])
        return httpx.Response(200, json={"text": " Open Timebox ", "private": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert client.post(PATH, headers=HEADERS, json=RECORDING).json() == {"text": "Open Timebox"}


@pytest.mark.parametrize("failure", [429, 500, None, [], {"text": " "}, {"text": "x" * 4001}, {"text": 42}])
def test_provider_failure_is_generic(client, monkeypatch, failure):
    async def post(self, url, **kwargs):
        if failure is None:
            raise httpx.ReadTimeout("private")
        if isinstance(failure, int):
            return httpx.Response(failure, text="private", request=httpx.Request("POST", url))
        return httpx.Response(200, json=failure, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    response = client.post(PATH, headers=HEADERS, json=RECORDING)
    assert response.status_code == 502 and "private" not in response.text


def test_retained_recording_is_not_copied_to_analytics(client, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4
    owner = uuid4()
    monkeypatch.setattr(voice, "current_owner", SimpleNamespace(get=lambda: owner))
    monkeypatch.setattr(voice, "check_voice_owner", lambda _: None)
    monkeypatch.setattr(voice.product_analytics, "voice", lambda *_: pytest.fail("Retained audio was exported"))

    async def transcribe(audio, hints):
        return "A local command"

    monkeypatch.setattr(voice.transcription, "transcribe", transcribe)
    result = client.post(PATH, headers=HEADERS, json={**RECORDING, "retained": True})
    assert result.json() == {"text": "A local command"}
