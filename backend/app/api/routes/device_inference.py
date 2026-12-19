"""Keep each phone inference exchange on the worker serving the original planner request."""
import asyncio
import json
from contextlib import aclosing
from uuid import UUID

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError

from app.api.routes import assistant
from app.services.device_inference import DeviceInference, device
from app.services.quick_tracking import QuickRequest


class Turn(BaseModel):
    model: str = Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")
    conversation: UUID | None = None
    body: dict


async def run(socket: WebSocket):
    await socket.accept()
    try:
        async with asyncio.timeout(135):
            turn = Turn.model_validate(await asyncio.wait_for(socket.receive_json(), 10))
            token = device.set(DeviceInference(socket, turn.model))
            try:
                if turn.conversation is None:
                    body = QuickRequest.model_validate(turn.body)
                    result = await assistant.quick_track(body, body.allow_assistant)
                    await socket.send_json(dict(kind="quick", data=result))
                else:
                    response = await assistant.send(str(turn.conversation), assistant.MessageRequest.model_validate(turn.body), socket)
                    async with aclosing(response.body_iterator) as stream:
                        async for event in stream:
                            if event.startswith("event: "):
                                name, raw = event.split("\ndata: ", 1)
                                await socket.send_json(dict(kind=name[7:], data=json.loads(raw)))
                await socket.send_json(dict(kind="end"))
            finally:
                device.reset(token)
    except WebSocketDisconnect:
        return
    except (ValidationError, ValueError, TimeoutError, HTTPException) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else None
        await socket.send_json(dict(kind="error", message=detail if isinstance(detail, str) else "Could not finish this request."))
    await socket.close()
