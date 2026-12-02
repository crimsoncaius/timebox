"""Claude models through the Anthropic Messages API, for the API runner.

Sampling, thinking and effort stay at the model's defaults, as the spec requires.
The conversation is append-only: each response's content goes back unchanged, so
thinking blocks and the cached prefix (tools, then system) stay valid.
"""

from __future__ import annotations

import anthropic

from scripts.mcp_benchmark.api_agent import Step, ToolCall
from scripts.mcp_benchmark.runner import HarnessError


class AnthropicProvider:
    def __init__(self, model: str, system: str, tools: list[dict], client: anthropic.Anthropic | None = None):
        self.client = client or anthropic.Anthropic(max_retries=4)
        self.model, self.system = model, system
        self.tools = [{"name": tool["name"], "description": tool.get("description", ""),
                       "input_schema": tool["inputSchema"]} for tool in tools]
        self.messages: list[dict] = []

    def user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def step(self) -> Step:
        try:
            response = self.client.messages.create(
                model=self.model, max_tokens=16000, system=self.system, tools=self.tools,
                messages=self.messages, cache_control={"type": "ephemeral"},
            )
        except (anthropic.RateLimitError, anthropic.APIConnectionError) as exc:
            raise HarnessError(f"Anthropic API unavailable: {exc}") from exc
        except anthropic.APIStatusError as exc:
            raise HarnessError(f"Anthropic API error {exc.status_code}: {exc.message}") from exc
        self.messages.append({"role": "assistant", "content": response.content})
        usage = response.usage
        step = Step(
            text="\n\n".join(block.text for block in response.content if block.type == "text"),
            usage={"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                   "cache_write_tokens": usage.cache_creation_input_tokens or 0,
                   "cache_read_tokens": usage.cache_read_input_tokens or 0},
            raw={"stop_reason": response.stop_reason, "content": [block.to_dict() for block in response.content]},
        )
        uses = [block for block in response.content if block.type == "tool_use"]
        if response.stop_reason == "tool_use":
            step.calls = [ToolCall(block.id, block.name, dict(block.input)) for block in uses]
        elif uses:
            # Cut off mid-call (max_tokens): the input may be incomplete, so the call is not run,
            # but every tool_use still needs a result for the conversation to stay valid.
            self.messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": block.id, "is_error": True,
                 "content": f"Not run: the response stopped ({response.stop_reason}) before the call was complete."}
                for block in uses]})
        return step

    def results(self, results) -> None:
        # All results of one response go back in a single user message.
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tool_call.id, "content": output, "is_error": failed}
            for tool_call, output, failed, _structured in results
        ]})
