"""Quick Tracking on the Dev account API. Only speech and model outputs are scripted."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fixture_host import disposable_fixture, prepare_fixture

PORT = 18426
MARKER = {"script": "quick-recovery-v1"}


def serve():
    prepare_fixture(PORT)
    from app.ai import transcription
    from app.services import assistant_agent, assistant_ambient
    from tests.test_assistant_loop import call
    from tests.test_assistant_tracking import scripted

    from scripts import dev_accounts

    # Reject the first output in the real specialist validator. Explicit
    # retry receives a valid tool call with the original request reference.
    calls = 0

    def models():
        nonlocal calls
        calls += 1
        decision = {"outcome": "track", "task_type": "unspecified", "effective_time": None, "question": None}
        if calls == 1:
            decision["task_type"] = "missing fixture type"
        return [scripted(call("TrackingDecision", decision))]

    def transcribe(request):
        payload = json.loads(request.content)
        assert payload["input_audio"]["format"] == "wav"
        assert payload["provider"] == {"data_collection": "deny"}
        assert payload["keyterms"] == ["Timebox"]
        return httpx.Response(200, json={"text": "Track a block named Reading"})

    # Only the transcriber's HTTP transport gets the in-process response.
    speech = SimpleNamespace(
        AsyncClient=lambda: httpx.AsyncClient(transport=httpx.MockTransport(transcribe)),
        HTTPError=httpx.HTTPError,
    )
    make_app = dev_accounts.create_app

    def create_app(*, review):
        app = make_app(review=review)
        dev_accounts.get_settings().openrouter_api_key = "fixture-only"

        @app.get("/ios-quick-fixture")
        def marker():
            return MARKER

        @app.get("/ios-quick-fixture/calls")
        def interpretations():
            return {"calls": calls}

        return app

    dev_accounts.API_PORT = PORT
    with (
        patch.object(dev_accounts, "create_app", create_app),
        patch.object(assistant_ambient, "decide_quick", AsyncMock(return_value="continue")),
        patch.object(assistant_agent, "create_models", models),
        patch.object(transcription, "httpx", speech),
    ):
        dev_accounts.main()


def disposable_quick():
    return disposable_fixture(
        __file__, PORT, "Quick Tracking", "/ios-quick-fixture", lambda data: data == MARKER
    )


if __name__ == "__main__":
    try:
        serve()
    except KeyboardInterrupt:
        pass
