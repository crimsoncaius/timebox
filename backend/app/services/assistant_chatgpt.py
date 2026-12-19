"""Responses streaming adapter for the local ChatGPT plan."""
import asyncio
import json
from contextlib import aclosing

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, convert_to_openai_messages
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.utils.function_calling import convert_to_openai_tool

from app.services.chatgpt_plan import API, PlanError, access_token
from app.services.device_inference import device


def history(messages):
    for msg in convert_to_openai_messages(messages):
        role = msg["role"]
        if role == "tool":
            yield dict(type="function_call_output", call_id=msg["tool_call_id"], output=msg["content"])
            continue
        if msg.get("content"):
            yield dict(role="developer" if role == "system" else role, content=msg["content"])
        for call in msg.get("tool_calls", []):
            yield dict(type="function_call", namespace="timebox", call_id=call["id"], **call["function"])


class ChatGPTPlan(BaseChatModel):
    model: str
    timeout: float

    @property
    def _llm_type(self):
        return "timebox-chatgpt-plan"

    def bind_tools(self, tools, tool_choice=None):
        functions = [dict(convert_to_openai_tool(t)["function"], type="function", strict=False) for t in tools]
        options = dict(tools=[dict(type="namespace", name="timebox", description="Timebox planner", tools=functions)])
        # The Assistant binds only the requested correction tool when forcing a call.
        if tool_choice:
            options["tool_choice"] = "required"
        return self.bind(**options)

    def _generate(self, messages, **kwargs):
        raise RuntimeError("Streaming only")

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        payload = dict(model=self.model, input=list(history(messages)), stream=True, store=False, **kwargs)
        current = device.get()
        source = current.events(payload) if current else self._local_events(payload)
        calls = 0
        async with aclosing(source):
            async for event in source:
                kind = event["type"]
                if kind == "response.output_text.delta":
                    yield ChatGenerationChunk(message=AIMessageChunk(content=event["delta"]))
                elif kind == "response.output_item.done" and event["item"]["type"] == "function_call":
                    item = event["item"]
                    call = dict(index=calls, id=item["call_id"], name=item["name"], args=item["arguments"])
                    calls += 1
                    yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[call]))
                elif kind == "response.completed":
                    yield ChatGenerationChunk(message=AIMessageChunk(
                        content="", response_metadata={"finish_reason": "tool_calls" if calls else "stop"}))
                    return
                elif kind in ("response.failed", "response.incomplete", "error"):
                    raise PlanError("ChatGPT could not complete this response. Check your plan usage in Settings.")
            raise httpx.ReadError("ChatGPT stream ended before completion")

    async def _local_events(self, payload):
        token = await asyncio.to_thread(access_token)
        async with (
            httpx.AsyncClient(timeout=self.timeout) as client,
            client.stream("POST", API + "/responses", headers={"Authorization": "Bearer " + token},
                          json=payload) as response,
        ):
            if response.status_code in (401, 403):
                raise PlanError("Reconnect ChatGPT in Settings to use your plan.")
            if response.status_code in (402, 429):
                raise PlanError("ChatGPT limit reached. Manage usage in Settings or try again later.")
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    yield json.loads(line[6:])
