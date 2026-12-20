"""SubQ choice decisions: one request shape, one answer check and one trace for every caller.

Callers own their instructions, choices and confidence thresholds. An answer
that is not a valid choice with a finite confidence in [0, 1] becomes None, so
the caller abstains instead of guessing. A failed request or malformed response
raises ProviderUnavailable. Traces never include the state, which can hold
names and titles (ADR 0037), or provider error text.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic

import httpx
from opentelemetry import trace

from app.ai.providers import ProviderUnavailable
from app.core.config import Settings, get_settings

URL = "https://api.subq.ai/v1/systemone"
MODEL = "subq-snap-1.3"

# Question name -> (instructions, {choice code: description}).
Questions = dict[str, tuple[str, dict[str, str]]]

_FAILURES = (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError)


@dataclass(frozen=True)
class Answer:
    choice: str
    confidence: float


def payload(state: dict, questions: Questions) -> dict:
    return {"model": MODEL, "state": state, "questions": {
        name: {"type": "choice", "instructions": instructions, "criteria": criteria}
        for name, (instructions, criteria) in questions.items()
    }}


def usable(answer: dict, criteria: dict[str, str]) -> Answer | None:
    choice, confidence = answer.get("choice"), answer.get("confidence")
    if (answer.get("type") != "choice" or not isinstance(choice, str) or choice not in criteria
            or isinstance(confidence, bool) or not isinstance(confidence, (int, float))
            or not math.isfinite(confidence) or not 0 <= confidence <= 1):
        return None
    return Answer(choice, float(confidence))


async def send(body: dict, timeout: float) -> dict:
    """The only asynchronous SubQ request. Tests and benchmarks replace this function."""
    async with asyncio.timeout(timeout), httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(URL, headers=_headers(get_settings()), json=body)
        return response.raise_for_status().json()


def send_sync(body: dict, timeout: float, settings: Settings) -> dict:
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=1.0)) as client:
        response = client.post(URL, json=body, headers=_headers(settings))
        response.raise_for_status()
        return response.json()


async def choose(state: dict, questions: Questions, *, timeout: float, stage: str) -> dict[str, Answer | None]:
    """One bounded SubQ call answering every question against the same state."""
    with _traced(stage) as span:
        try:
            return _accept(span, await send(payload(state, questions), timeout), questions)
        except _FAILURES:
            raise ProviderUnavailable("SubQ decision unavailable") from None


def choose_sync(state: dict, questions: Questions, *, timeout: float, stage: str,
                settings: Settings | None = None) -> dict[str, Answer | None]:
    with _traced(stage) as span:
        try:
            return _accept(span, send_sync(payload(state, questions), timeout, settings or get_settings()), questions)
        except _FAILURES:
            raise ProviderUnavailable("SubQ decision unavailable") from None


def _headers(settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.subq_api_key}"}


def _accept(span, data: dict, questions: Questions) -> dict[str, Answer | None]:
    if isinstance(data.get("model"), str):
        span.set_attribute("llm.model_name", data["model"])
    usage = data.get("usage")
    if isinstance(usage, dict):
        for source, target in (("input_tokens", "prompt"), ("output_tokens", "completion")):
            if type(usage.get(source)) is int and usage[source] >= 0:
                span.set_attribute(f"llm.token_count.{target}", usage[source])
    answers = data["answers"]
    return {name: usable(answers[name], criteria) for name, (_, criteria) in questions.items()}


@contextmanager
def _traced(stage: str) -> Iterator[trace.Span]:
    tracer = trace.get_tracer(__name__)
    with tracer.start_as_current_span("subq.decision", record_exception=False, set_status_on_exception=False) as span:
        span.set_attributes({"openinference.span.kind": "LLM", "llm.provider": "subq", "llm.model_name": MODEL,
                             "subq.stage": stage})
        started = monotonic()
        try:
            yield span
        except ProviderUnavailable:
            span.set_status(trace.Status(trace.StatusCode.ERROR, "SubQ decision unavailable"))
            raise
        finally:
            span.set_attribute("subq.latency_ms", (monotonic() - started) * 1000)
