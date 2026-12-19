"""One authenticated Android turn. Only model inputs and normalized outputs cross this socket."""
import asyncio
from contextvars import ContextVar
from uuid import uuid4

from fastapi import WebSocket

from app.core.config import get_settings
from app.services.chatgpt_plan import PlanError


class DeviceInference:
    def __init__(self, socket: WebSocket, model: str):
        self.socket = socket
        self.model = model
        self.lock = asyncio.Lock()
        # Never send part of this turn to a server-billed model, including summary or routing.
        self.settings = get_settings().model_copy(update=dict(
            local_chatgpt=True, openai_api_key=None, openrouter_api_key=None, subq_api_key=None,
            assistant_policy_path=None, assistant_model_retries=0,
        ))

    async def events(self, payload):
        async with self.lock:
            call = str(uuid4())
            allowed = {f["name"] for group in payload.get("tools", []) for f in group["tools"]}
            await self.socket.send_json(dict(kind="infer", call=call, payload=payload))
            size = 0
            while True:
                frame = await self.socket.receive_json()
                if frame.get("call") != call:
                    # An optional summary may have timed out before this call started.
                    continue
                size += len(str(frame))
                if size > 1_000_000:
                    raise PlanError("The model reply was too large.")
                kind = frame.get("type")
                if kind == "response.completed":
                    yield frame
                    return
                if kind == "response.output_text.delta" and isinstance(frame.get("delta"), str):
                    yield frame
                elif kind == "response.output_item.done":
                    item = frame["item"]
                    if item.get("type") != "function_call" or item.get("name") not in allowed:
                        raise PlanError("Unexpected Assistant tool.")
                    yield frame
                elif kind == "limit":
                    raise PlanError("ChatGPT usage limit reached. Check usage in Settings.")
                elif kind == "reconnect":
                    raise PlanError("Reconnect ChatGPT in Settings.")
                else:
                    raise PlanError("The phone could not complete the ChatGPT request.")


device: ContextVar[DeviceInference | None] = ContextVar("device_inference", default=None)


def assistant_settings():
    current = device.get()
    return current.settings if current else get_settings()
