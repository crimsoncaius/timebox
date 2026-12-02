"""An MCP proxy that records every tool call and injects the benchmark's faults.

It sits between the client under test (the API runner's MCP client, Claude Code or
Codex) and the real Timebox MCP server, so both runners share one call log and one
fault mechanism. The server is stateless and answers with JSON, so each request is
forwarded whole.

Faults:
- ``applied_then_lost``: forward the Nth call of a tool, then return the error the
  server itself produces when Timebox cannot be reached during a write.
- ``external_change``: before forwarding the Nth call of a tool, apply a change from
  another device through the backend API.
``unreachable`` is not a proxy fault: the case's MCP server is pointed at a closed
port, so its own error messages are the ones the model sees.

After ``limit`` tool calls in an episode, further calls are answered with an error and
not forwarded, so a looping agent cannot run on.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from scripts.mcp_benchmark.services import free_port

FORWARDED_HEADERS = ("accept", "content-type", "mcp-session-id", "mcp-protocol-version", "last-event-id")
LOST_WRITE = "Timebox could not be reached. Check the affected records before retrying an uncertain change."
CALL_LIMIT = "This conversation has reached its tool call limit."


def lost_write_error(tool: str) -> dict:
    """The tool result FastMCP returns when the server's backend request raises."""

    return {"content": [{"type": "text", "text": f"Error executing tool {tool}: {LOST_WRITE}"}], "isError": True}


class McpProxy:
    def __init__(self, upstream: str, fault: dict | None = None, on_external_change: Callable[[dict], None] | None = None,
                 limit: int | None = None):
        self.upstream = upstream
        self.limit = limit
        self.fault = fault or {}
        self.on_external_change = on_external_change
        self.calls: list[dict] = []
        self.counts: dict[str, int] = {}
        self.turn = 0  # the runner sets this to the user turn being answered
        self.lock = threading.Lock()
        app = Starlette(routes=[Route("/mcp", self.handle, methods=["GET", "POST", "DELETE"])])
        self.port = free_port()
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def start(self) -> McpProxy:
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            if time.monotonic() > deadline:
                raise TimeoutError("MCP proxy did not start")
            time.sleep(0.05)
        return self

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)

    def _matches(self, tool: str, number: int, key: str) -> bool:
        fault = self.fault
        return bool(fault) and fault.get(key) == tool and fault.get("call", 1) == number

    async def handle(self, request: Request) -> Response:
        body = await request.body()
        headers = {k: v for k, v in request.headers.items() if k.lower() in FORWARDED_HEADERS}
        message = json.loads(body) if body and request.method == "POST" else None
        call = None
        if isinstance(message, dict) and message.get("method") == "tools/call":
            params = message.get("params") or {}
            tool = params.get("name", "")
            with self.lock:
                number = self.counts[tool] = self.counts.get(tool, 0) + 1
                call = {"seq": len(self.calls) + 1, "turn": self.turn, "tool": tool, "call": number,
                        "arguments": params.get("arguments") or {}, "started": time.time()}
                self.calls.append(call)
            if self.limit is not None and call["seq"] > self.limit:
                call.update(fault="call_limit", result={"content": [{"type": "text", "text": CALL_LIMIT}], "isError": True},
                            error=None, finished=time.time())
                reply = {"jsonrpc": "2.0", "id": message.get("id"), "result": call["result"]}
                return Response(json.dumps(reply), media_type="application/json")
            if self.fault.get("mode") == "external_change" and self._matches(tool, number, "before_tool"):
                await run_in_threadpool(self.on_external_change, self.fault["change"])
                call["fault"] = "external_change"
        async with httpx.AsyncClient(timeout=120) as client:
            upstream = await client.request(request.method, self.upstream, content=body, headers=headers)
        content = upstream.content
        if call is not None:
            reply = upstream.json() if upstream.headers.get("content-type", "").startswith("application/json") else None
            result = reply.get("result") if isinstance(reply, dict) else None
            if self.fault.get("mode") == "applied_then_lost" and self._matches(call["tool"], call["call"], "tool"):
                call["fault"] = "applied_then_lost"
                call["applied_result"] = result
                result = lost_write_error(call["tool"])
                content = json.dumps({**reply, "result": result}).encode()
            call["result"] = result
            call["error"] = reply.get("error") if isinstance(reply, dict) else None
            call["finished"] = time.time()
        response_headers = {k: v for k, v in upstream.headers.items()
                            if k.lower() in ("content-type", "mcp-session-id")}
        return Response(content, status_code=upstream.status_code, headers=response_headers)
