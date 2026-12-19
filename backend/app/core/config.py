from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

SUBQ_CHOICE_URL = "https://api.subq.ai/v1/systemone"
SUBQ_CHOICE_MODEL = "subq-snap-1.3"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", Path(__file__).resolve().parents[2] / ".env"),
        env_file_encoding="utf-8", extra="ignore",
    )

    database_url: str = "postgresql://timebox:timebox@localhost:5432/timebox"
    app_timezone: str = "America/New_York"
    cors_origins: str = "http://localhost:5174,http://127.0.0.1:5174"
    cors_origin_regex: str | None = None
    # When set, every /days, /settings and /task-types request must send a matching
    # X-API-Key header. Unset (the default) leaves the API open, as it was before.
    api_key: str | None = None
    supabase_url: str = ""
    supabase_publishable_key: str = Field(default="", repr=False)
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri: str | None = None
    google_token_key: str | None = None
    # Opt in only on an isolated development database. Never a production cutover.
    activity_tracking_dev: bool = False
    openai_api_key: str | None = Field(default=None, repr=False)
    local_chatgpt: bool = False
    ambient_local_router: bool = False
    subq_api_key: str | None = Field(default=None, repr=False)
    openai_assistant_model: str = "gpt-6.1-terra"
    openrouter_api_key: str | None = None
    quick_tracking_decision_model: str = "liquid/d1-ultra"
    quick_tracking_extraction_model: str = "z-ai/glm-5.3-flash"
    quick_tracking_fallback_model: str = "z-ai/glm-5.3-flash"
    quick_tracking_retry_window_minutes: int = Field(default=15, ge=1, le=1440)
    # Kept for historical provider comparisons in scripts.assistant_decisions only.
    jev_api_key: str | None = Field(default=None, repr=False)
    typesafe_model: str = "jev-1.13.0"
    # Explicit opt-in telemetry; credentials stay on the backend.
    assistant_trace_endpoint: str | None = None
    assistant_trace_api_key: str | None = None
    assistant_policy_path: str | None = None
    # Conversational Assistant chat model, then comma-separated fallbacks tried in
    # order. A request is retried or handed on only before it produced output.
    assistant_chat_model: str = "z-ai/glm-5.3-flash"
    assistant_chat_fallback_models: str = ""
    assistant_model_retries: int = Field(default=1, ge=0, le=3)
    assistant_model_timeout_seconds: float = Field(default=115, gt=0, le=115)
    # Independent reads in one round run concurrently up to this limit.
    # SQLite databases always run them one at a time.
    assistant_read_concurrency: int = Field(default=4, ge=1, le=16)
    # Rolling-summary model for long conversations; defaults to the chat model.
    assistant_summary_model: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
