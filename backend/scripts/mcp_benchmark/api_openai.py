"""OpenAI models through the Responses API, for the API runner.

Sampling and reasoning effort stay at the model's defaults. Output items, including
reasoning items, go back unchanged on the next request. ``OPENAI_BASE_URL`` may point
at a compatible endpoint.
"""

from __future__ import annotations

import json

import openai

from scripts.mcp_benchmark.api_agent import Step, ToolCall
from scripts.mcp_benchmark.runner import HarnessError


def arguments(text: str | None):
    """Function arguments as sent. Malformed JSON goes to the server unparsed, which
    rejects it, so the model sees the error as it would from any host."""

    try:
        return json.loads(text or "{}")
    except json.JSONDecodeError:
        return {"arguments": text}


class OpenAIProvider:
    def __init__(self, model: str, system: str, tools: list[dict], client: openai.OpenAI | None = None):
        self.client = client or openai.OpenAI(max_retries=4)
        self.model, self.system = model, system
        self.tools = [{"type": "function", "name": tool["name"], "description": tool.get("description", ""),
                       "parameters": tool["inputSchema"], "strict": False} for tool in tools]
        self.items: list = []

    def user(self, text: str) -> None:
        self.items.append({"role": "user", "content": text})

    def step(self) -> Step:
        try:
            response = self.client.responses.create(model=self.model, instructions=self.system, input=self.items,
                                                    tools=self.tools, store=False,
                                                    include=["reasoning.encrypted_content"])
        except (openai.RateLimitError, openai.APIConnectionError) as exc:
            raise HarnessError(f"OpenAI API unavailable: {exc}") from exc
        except openai.APIStatusError as exc:
            raise HarnessError(f"OpenAI API error {exc.status_code}: {exc.message}") from exc
        output = [item.model_dump(exclude_none=True) for item in response.output]
        self.items += output
        usage = response.usage
        # input_tokens includes the cached and newly cached tokens; output_tokens includes reasoning.
        cached, written = usage.input_tokens_details.cached_tokens, usage.input_tokens_details.cache_write_tokens
        return Step(
            text=response.output_text or "",
            calls=[ToolCall(item["call_id"], item["name"], arguments(item.get("arguments")))
                   for item in output if item.get("type") == "function_call"],
            usage={"input_tokens": usage.input_tokens - cached - written, "cache_write_tokens": written,
                   "cache_read_tokens": cached, "output_tokens": usage.output_tokens,
                   "reasoning_tokens": usage.output_tokens_details.reasoning_tokens},
            raw={"status": response.status, "output": output},
        )

    def results(self, results) -> None:
        self.items += [{"type": "function_call_output", "call_id": tool_call.id, "output": output}
                       for tool_call, output, _failed, _structured in results]
