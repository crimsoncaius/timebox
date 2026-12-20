"""Which provider serves a request, and whether each kind of AI work can run.

A phone turn replaces the conversational providers: chat and in-turn OpenAI
decisions. SubQ routing and background Task Type inference keep using the
server's credentials whichever provider served the turn.
"""

from __future__ import annotations

from typing import Literal

from app.ai.device import device
from app.core.config import Settings, get_settings

ChatProvider = Literal["phone", "chatgpt_plan", "openai", "openrouter"]


class ProviderUnavailable(RuntimeError):
    """A provider call failed or returned unusable output.

    It never carries provider text, which can contain credentials or user data.
    """


def chat_provider() -> ChatProvider:
    """The provider for this request's chat model. OpenRouter is the default."""
    if device.get() is not None:
        return "phone"
    settings = get_settings()
    if settings.local_chatgpt:
        return "chatgpt_plan"
    if settings.openai_api_key:
        return "openai"
    return "openrouter"


def chat_ready() -> bool:
    return chat_provider() != "openrouter" or bool(get_settings().openrouter_api_key)


def uses_chatgpt_plan() -> bool:
    """A ChatGPT plan, on the phone or this computer, chooses the chat model at runtime."""
    return chat_provider() in ("phone", "chatgpt_plan")


def local_chatgpt_plan() -> bool:
    """This single-user server signs in to a ChatGPT plan itself."""
    return get_settings().local_chatgpt


def check_configuration() -> None:
    settings = get_settings()
    if settings.local_chatgpt and (settings.openai_api_key or settings.openrouter_api_key):
        raise RuntimeError("Unset OPENAI_API_KEY and OPENROUTER_API_KEY for LOCAL_CHATGPT")


def decisions_ready(settings: Settings | None = None) -> bool:
    """SubQ choice decisions. A phone turn keeps them."""
    return bool((settings or get_settings()).subq_api_key)


def turn_structured_ready() -> bool:
    """OpenAI JSON decisions inside an Assistant turn. A phone turn never uses the server's key."""
    return device.get() is None and bool(get_settings().openai_api_key)


def background_structured_ready() -> bool:
    """OpenAI JSON decisions for server jobs such as Task Type inference (ADR 0035)."""
    return bool(get_settings().openai_api_key)


def transcription_ready() -> bool:
    return bool(get_settings().openrouter_api_key)


def secrets(settings) -> list[str | None]:
    """Every AI provider credential, for redaction at export boundaries."""
    return [settings.openai_api_key, settings.subq_api_key, settings.openrouter_api_key, settings.jev_api_key]
