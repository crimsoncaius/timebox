"""Evaluation-only OpenAI transport for Timebox chat and structured voice decisions."""

from contextlib import contextmanager
from unittest.mock import patch

from app.ai.openai_chat import URL as URL
from app.ai.openai_chat import OpenAIChat as Chat
from app.services import assistant_agent


@contextmanager
def openai_candidate(model, key):
    chat = Chat(model=model, key=key, usage=[])

    with patch.object(assistant_agent, "create_models", return_value=[chat]):
        yield chat.usage
