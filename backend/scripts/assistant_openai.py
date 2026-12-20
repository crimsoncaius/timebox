"""Evaluation-only OpenAI transport for Timebox chat and structured voice decisions."""

from contextlib import contextmanager
from unittest.mock import patch

from app.services import assistant_agent
from app.services.assistant_openai import URL as URL
from app.services.assistant_openai import OpenAIChat as Chat


@contextmanager
def openai_candidate(model, key):
    chat = Chat(model=model, key=key, usage=[])

    with patch.object(assistant_agent, "create_models", return_value=[chat]):
        yield chat.usage
