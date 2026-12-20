"""Direct OpenAI decisions that return one JSON-schema object.

Screen commands and background Task Type inference use these. Both need
OPENAI_API_KEY and do not run on OpenRouter or a ChatGPT plan (ADR 0038). Any
failed request, incomplete answer or schema mismatch raises ProviderUnavailable.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TypeVar

import httpx
from pydantic import BaseModel

from app.ai.openai_chat import URL
from app.ai.providers import ProviderUnavailable
from app.core.config import get_settings

T = TypeVar("T", bound=BaseModel)

_FAILURES = (TimeoutError, httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError)


async def complete_json(schema: type[T], system: str, user: str, *, max_tokens: int, timeout: float,
                        name: str | None = None) -> T:
    try:
        async with asyncio.timeout(timeout), httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(URL, headers=_headers(), json=_body(schema, system, user, max_tokens, name))
            return _result(schema, response.raise_for_status().json())
    except _FAILURES:
        raise ProviderUnavailable("OpenAI structured output unavailable") from None


@contextmanager
def session(*, timeout: float, connect: float = 2) -> Iterator[Callable[..., BaseModel]]:
    """One synchronous connection for dependent questions: ask(schema, system, user, max_tokens=)."""
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=connect)) as client:

        def ask(schema: type[T], system: str, user: str, *, max_tokens: int, name: str | None = None) -> T:
            try:
                response = client.post(URL, headers=_headers(), json=_body(schema, system, user, max_tokens, name))
                response.raise_for_status()
                return _result(schema, response.json())
            except _FAILURES:
                raise ProviderUnavailable("OpenAI structured output unavailable") from None

        yield ask


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {get_settings().openai_api_key}"}


def _body(schema: type[BaseModel], system: str, user: str, max_tokens: int, name: str | None) -> dict:
    return {
        "model": get_settings().openai_assistant_model,
        "store": False,
        "max_completion_tokens": max_tokens,
        "reasoning_effort": "none",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {
            "name": name or schema.__name__, "strict": True, "schema": schema.model_json_schema(),
        }},
    }


def _result(schema: type[T], data: dict) -> T:
    choice = data["choices"][0]
    if choice["finish_reason"] != "stop" or choice["message"].get("refusal"):
        raise ValueError("Incomplete structured output")
    return schema.model_validate_json(choice["message"]["content"])
