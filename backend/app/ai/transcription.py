"""Cloud voice transcription through OpenRouter, with provider data collection denied."""

from __future__ import annotations

import asyncio

import httpx

from app.ai.providers import ProviderUnavailable
from app.core.config import get_settings

URL = "https://openrouter.ai/api/v1/audio/transcriptions"
MODEL = "microsoft/mai-transcribe-2.5"


async def transcribe(wav: str, hints: list[str], *, timeout: float = 8) -> str | None:
    """Text for base64 WAV audio, or None when the provider returned no text."""
    payload = {
        "model": MODEL, "language": "en", "input_audio": {"data": wav, "format": "wav"},
        "provider": {"data_collection": "deny"}, "keyterms": hints,
    }
    try:
        async with asyncio.timeout(timeout), httpx.AsyncClient() as client:
            response = await client.post(URL, json=payload,
                                         headers={"Authorization": f"Bearer {get_settings().openrouter_api_key}"})
            response.raise_for_status()
            result = response.json()
    except (TimeoutError, httpx.HTTPError, ValueError):
        raise ProviderUnavailable("Transcription unavailable") from None
    text = result.get("text") if isinstance(result, dict) else None
    return text if isinstance(text, str) else None
