"""Evaluation-only OpenAI transport for Timebox chat and structured voice decisions."""

from contextlib import contextmanager
from unittest.mock import patch

import httpx

from app.services import assistant_agent
from app.services import quick_tracking_interpretation as language
from app.services.assistant_openai import URL
from app.services.assistant_openai import OpenAIChat as Chat
from app.services.quick_tracking_provider import CHAT


@contextmanager
def openai_candidate(model, key):
    chat = Chat(model=model, key=key, usage=[])

    async def structured(payload, endpoint=None):
        assert endpoint == CHAT
        body = dict(
            model=model,
            messages=payload["messages"],
            response_format=payload["response_format"],
            reasoning_effort="none",
            max_completion_tokens=2048,
        )
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(URL, json=body, headers={"Authorization": "Bearer " + key})
            data = response.raise_for_status().json()
        chat.usage.append({"stage": body["response_format"]["json_schema"]["name"], **data["usage"]})
        return data, dict(model_calls=1, cost_usd=None), {"input": body, "output": data, "errors": []}

    async def choose(payload, name):
        return await language.structured_choice(payload, name, {"model_calls": 0, "cost_usd": 0}, [])

    with (
        patch.object(language, "choose", choose),
        patch.object(language, "provider_request", structured),
        patch.object(assistant_agent, "create_models", return_value=[chat]),
    ):
        yield chat.usage
