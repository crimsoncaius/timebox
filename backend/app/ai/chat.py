"""Assistant chat models: provider choice, ordered fallback and bounded transient retries.

A request is retried, or handed to the next configured model, only when it
failed before producing any output chunk. Once a chunk exists it may already be
visible to the user, so a later failure ends the attempt instead of streaming a
second copy of the answer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from contextlib import AsyncExitStack, asynccontextmanager

import httpx

from app.ai import providers
from app.ai.device import device
from app.core.config import get_settings

TRANSIENT_STATUS = {408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 529}
# A model that the provider no longer serves can still be replaced by the next one.
FALLBACK_STATUS = TRANSIENT_STATUS | {404}
MAX_BACKOFF_SECONDS = 4.0


class EmptyModelResponse(RuntimeError):
    def __init__(self):
        super().__init__("The model returned no response.")


def chat_model_ids() -> list[str]:
    """The configured chat model followed by its ordered fallbacks."""
    provider = providers.chat_provider()
    if provider == "phone":
        return [device.get().model]
    if provider == "chatgpt_plan":
        from app.ai.chatgpt_plan import load
        return [load().get("model", "chatgpt")]
    settings = get_settings()
    if provider == "openai":
        return [settings.openai_assistant_model]
    ids = [settings.assistant_chat_model.strip()]
    ids += [value.strip() for value in settings.assistant_chat_fallback_models.split(",")]
    return list(dict.fromkeys(value for value in ids if value))


def create_chat_model(model_id: str, *, max_tokens: int = 4096, timeout: float | None = None):
    """A streaming chat model for this request's provider. Retries belong to call_with_fallback."""
    settings = get_settings()
    timeout = settings.assistant_model_timeout_seconds if timeout is None else timeout
    provider = providers.chat_provider()
    if provider in ("phone", "chatgpt_plan"):
        from app.ai.chatgpt_chat import ChatGPTPlan
        return ChatGPTPlan(model=model_id, timeout=timeout)
    if provider == "openai":
        from app.ai.openai_chat import OpenAIChat
        return OpenAIChat(model=model_id, key=settings.openai_api_key, max_tokens=max_tokens, timeout=timeout)
    from langchain_openrouter import ChatOpenRouter

    model = ChatOpenRouter(model=model_id, api_key=settings.openrouter_api_key,
                           max_tokens=max_tokens, max_retries=0, timeout=int(timeout * 1000))
    # Adapter 0.2.8 leaves the SDK's retry setting UNSET at max_retries=0,
    # which otherwise enables its hour-long default retry policy. Retries are
    # owned by call_with_fallback, where they cannot duplicate streamed text.
    model.client.sdk_configuration.retry_config = None
    return model


@asynccontextmanager
async def one_off(model):
    """Close the OpenRouter SDK's clients after a single call. Other adapters open one per request."""
    from langchain_openrouter import ChatOpenRouter

    async with AsyncExitStack() as clients:
        if isinstance(model, ChatOpenRouter):
            clients.enter_context(model.client)
            await clients.enter_async_context(model.client)
        yield model


def model_name(runnable) -> str | None:
    """Model ID of a chat model or a tool binding around one."""
    for _ in range(4):
        name = getattr(runnable, "model_name", None) or getattr(runnable, "model", None)
        if isinstance(name, str):
            return name
        runnable = getattr(runnable, "bound", None)
        if runnable is None:
            return None
    return None


def status_code(error) -> int | None:
    for value in (getattr(error, "status_code", None), getattr(getattr(error, "response", None), "status_code", None),
                  getattr(getattr(error, "raw_response", None), "status_code", None)):
        if isinstance(value, int):
            return value
    return None


def transient(error: BaseException) -> bool:
    if isinstance(error, (TimeoutError, EmptyModelResponse, httpx.TimeoutException, httpx.TransportError)):
        return True
    if type(error).__name__ in {"NoResponseError", "APIConnectionError", "APITimeoutError"}:
        return True
    return status_code(error) in TRANSIENT_STATUS


def replaceable(error: BaseException) -> bool:
    return transient(error) or status_code(error) in FALLBACK_STATUS


def backoff(error: BaseException, attempt: int) -> float:
    response = getattr(error, "raw_response", None) or getattr(error, "response", None)
    try:
        retry_after = float(response.headers.get("retry-after"))
    except (AttributeError, TypeError, ValueError):
        retry_after = None
    delay = retry_after if retry_after is not None else 0.5 * 2 ** attempt
    return max(0.0, min(delay, MAX_BACKOFF_SECONDS))


class Progress:
    """Whether the current request has produced any output chunk yet."""

    def __init__(self):
        self.produced = False


async def call_with_fallback(candidates: Sequence, attempt_once, *, retries: int | None = None, on_attempt=None):
    """Run attempt_once(candidate, progress) across candidates in order.

    A failure after attempt_once set progress.produced is never retried.
    Transient failures retry the same model up to `retries` times; a transient
    or unavailable-model failure then moves on to the next candidate.
    """
    retries = get_settings().assistant_model_retries if retries is None else retries
    for index, candidate in enumerate(candidates):
        for attempt in range(max(0, retries) + 1):
            if on_attempt:
                on_attempt(candidate, index, attempt)
            progress = Progress()
            try:
                return await attempt_once(candidate, progress)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if progress.produced:
                    raise
                if transient(error) and attempt < retries:
                    await asyncio.sleep(backoff(error, attempt))
                    continue
                if replaceable(error) and index < len(candidates) - 1:
                    break
                raise
    raise RuntimeError("No Assistant chat model is configured.")
