import asyncio
import base64
import io
import wave
from uuid import UUID

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import get_settings
from app.db.session import get_engine
from app.services.account_context import current_owner
from app.services.accounts import bind_planner

SAMPLE_RATE = 16_000
MAX_BYTES = SAMPLE_RATE * 2 * 30
MAX_BODY = MAX_BYTES * 4 // 3 + 32_768
MODEL = "microsoft/mai-transcribe-2.5"


class Recording(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pcm: str = Field(min_length=1, max_length=MAX_BYTES * 4 // 3)
    hints: list[str] = Field(default_factory=list, max_length=40)

    @field_validator("hints")
    @classmethod
    def validate_hints(cls, hints: list[str]) -> list[str]:
        if any(not 2 <= len(term.strip()) <= 64 or len(term) > 64 or not term.isprintable() for term in hints):
            raise ValueError("Invalid hint")
        return hints

    def wav(self) -> str:
        pcm = base64.b64decode(self.pcm, validate=True)
        if not 0 < len(pcm) <= MAX_BYTES or len(pcm) % 2:
            raise ValueError("Invalid PCM")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as audio:
            audio.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
            audio.writeframes(pcm)
        return base64.b64encode(buffer.getvalue()).decode("ascii")


def check_voice_owner(owner: UUID) -> None:
    with get_engine().connect() as connection:
        bind_planner(connection, owner)


async def transcribe(request: Request) -> dict[str, str]:
    settings = get_settings()
    owner = current_owner.get()
    if not settings.openrouter_api_key or (owner is None and not settings.api_key):
        raise HTTPException(503, "Cloud transcription is not configured.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "Recording too large.")
        body.extend(chunk)
    try:
        recording = Recording.model_validate_json(body)
        audio = recording.wav()
    except ValueError:
        raise HTTPException(400, "Invalid voice recording.") from None
    payload = {
        "model": MODEL, "language": "en", "input_audio": {"data": audio, "format": "wav"},
        "provider": {"data_collection": "deny"}, "keyterms": recording.hints,
    }
    if owner is not None:
        await asyncio.to_thread(check_voice_owner, owner)
    try:
        async with asyncio.timeout(8), httpx.AsyncClient() as client:
            response = await client.post("https://openrouter.ai/api/v1/audio/transcriptions", json=payload,
                                         headers={"Authorization": f"Bearer {settings.openrouter_api_key}"})
            response.raise_for_status()
            result = response.json()
    except (TimeoutError, httpx.HTTPError, ValueError):
        raise HTTPException(502, "Cloud transcription unavailable.") from None
    text = result.get("text") if isinstance(result, dict) else None
    if not isinstance(text, str) or not 0 < len(text.strip()) <= 4000:
        raise HTTPException(502, "No usable transcript.")
    if owner is not None:
        await asyncio.to_thread(check_voice_owner, owner)
    return {"text": text.strip()}
