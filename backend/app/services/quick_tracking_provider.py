"""Model transport and Phoenix spans for Quick Tracking."""
import asyncio
import json
import math
import time

import httpx
from fastapi import HTTPException
from opentelemetry import trace

from app.core.config import get_settings

DECISIONS = "https://openrouter.ai/api/alpha/decisions"
CHAT = "https://openrouter.ai/api/v1/chat/completions"
tracer = trace.get_tracer(__name__)


class ProviderFailure(Exception):
    def __init__(self, attempts, status=None):
        super().__init__("Quick Tracking provider request failed")
        self.attempts = attempts
        self.status = status


def reported_cost(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


async def provider_request(payload, endpoint=DECISIONS):
    settings = get_settings()
    key = settings.openrouter_api_key
    if settings.openai_api_key:
        from app.services.assistant_openai import URL
        endpoint = URL
        key = settings.openai_api_key
        payload = dict(model=settings.openai_assistant_model, messages=payload["messages"],
                       response_format=payload["response_format"], reasoning_effort="none", max_completion_tokens=2048)
    if not key:
        raise HTTPException(503, "OpenRouter credentials are missing.")
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=8) as client:
        for attempt in (1, 2):
            try:
                async with asyncio.timeout(8):
                    data = await _post(client, endpoint, payload, key)
                break
            except (TimeoutError, httpx.TransportError, httpx.HTTPStatusError) as error:
                status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
                if attempt == 2 or (status is not None and status not in (408, 429) and status < 500):
                    raise ProviderFailure(attempt, status) from error
                await asyncio.sleep(0.25)
            except ValueError as error:
                raise ProviderFailure(attempt) from error
    raw_usage = data.get("usage")
    raw_usage = raw_usage if isinstance(raw_usage, dict) else {}
    usage = {
        **raw_usage,
        "model_calls": attempt,
        "known_cost_usd": reported_cost(raw_usage.get("cost")),
        "provider_latency_ms": round((time.perf_counter() - started) * 1000, 2),
        "cost_usd": reported_cost(raw_usage.get("cost")) if attempt == 1 else None,
        "provider": data.get("provider"),
    }
    return data, usage, {"input": payload, "output": data, "errors": []}


async def _post(client, endpoint, payload, key):
    url = httpx.URL(endpoint)
    provider = "openrouter" if endpoint in (CHAT, DECISIONS) else "openai"
    with tracer.start_as_current_span(f"quick_tracking.{provider}", attributes={
        "openinference.span.kind": "LLM",
        "llm.provider": provider,
        "llm.model_name": payload["model"],
        "input.value": json.dumps(payload),
        "input.mime_type": "application/json",
        "server.address": url.host,
        "url.path": url.path,
    }) as span:
        response = await client.post(endpoint, json=payload, headers={"Authorization": f"Bearer {key}"})
        span.set_attribute("http.response.status_code", response.status_code)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid provider response")
        span.set_attribute("output.value", json.dumps(data))
        span.set_attribute("output.mime_type", "application/json")
        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        for source, target in (("prompt_tokens", "prompt"), ("completion_tokens", "completion"), ("total_tokens", "total")):
            if type(usage.get(source)) is int:
                span.set_attribute(f"llm.token_count.{target}", usage[source])
        return data


def structured_payload(model, instructions, state, schema_name, schema):
    return {
        "model": model,
        "temperature": 0,
        "max_tokens": 2048,
        "provider": {"require_parameters": True},
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps(state)},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": schema},
        },
    }
