"""Streaming Chat Completions adapter for a direct OpenAI key."""
import json

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, convert_to_openai_messages
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import SecretStr

URL = "https://api.openai.com/v1/chat/completions"


class OpenAIChat(BaseChatModel):
    model: str
    key: SecretStr
    usage: list[dict] | None = None
    timeout: float = 110
    max_tokens: int = 4096

    @property
    def _llm_type(self):
        return "timebox-openai"

    def bind_tools(self, tools, tool_choice=None):
        options = {"tools": [convert_to_openai_tool(tool) for tool in tools]}
        if tool_choice:
            options["tool_choice"] = {"type": "function", "function": {"name": tool_choice}}
        return self.bind(**options)

    def _generate(self, messages, **kwargs):
        raise RuntimeError("Streaming only")

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        payload = dict(
            model=self.model,
            messages=convert_to_openai_messages(messages),
            stream=True,
            stream_options={"include_usage": True},
            reasoning_effort="none",
            max_completion_tokens=self.max_tokens,
            **kwargs,
        )
        headers = {"Authorization": "Bearer " + self.key.get_secret_value()}
        async with (
            httpx.AsyncClient(timeout=self.timeout) as client,
            client.stream("POST", URL, json=payload, headers=headers) as response,
        ):
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line == "data: [DONE]":
                    return
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                if self.usage is not None and event.get("usage"):
                    self.usage.append({"stage": "chat", **event["usage"]})
                for choice in event["choices"]:
                    delta = choice["delta"]
                    tools = [
                        {
                            "index": call["index"],
                            "id": call.get("id"),
                            "name": call["function"].get("name"),
                            "args": call["function"].get("arguments", ""),
                        }
                        for call in delta.get("tool_calls", [])
                    ]
                    metadata = (
                        {"finish_reason": choice["finish_reason"]} if choice.get("finish_reason") else {}
                    )
                    chunk = AIMessageChunk(
                        content=delta.get("content") or "", tool_call_chunks=tools, response_metadata=metadata
                    )
                    yield ChatGenerationChunk(message=chunk)
            raise httpx.ReadError("OpenAI stream ended without a completion marker")
