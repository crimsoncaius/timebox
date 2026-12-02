"""The API runner's host: a provider tool loop over the episode's MCP proxy.

Every model sees the same thing: the MCP server's tools passed unchanged as native
tools (name, description, inputSchema) and one system prompt, a short host preamble
with the local date plus the server's instructions. Tool calls go through the MCP
proxy, so call logs, faults and the call limit match the CLI runner.

Paid providers need a spending cap. ``Budget`` counts the cost of every response and
stops the run when the cap is reached. The ``replay`` provider drives the same loop
from ``probes.json`` at no cost, which checks the loop end to end.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field

import httpx

from scripts.mcp_benchmark.clock import Anchor, resolve
from scripts.mcp_benchmark.environment import Template
from scripts.mcp_benchmark.probe import _fill
from scripts.mcp_benchmark.runner import HarnessError, StopRun, Turn, add_usage

RPC_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
MAX_ROUNDS = 30

# USD per million tokens: input, output. Cache writes cost 1.25x input and cache reads 0.1x.
ANTHROPIC_PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


class BudgetExceeded(StopRun):
    """The run's spending cap was reached; the runner stops."""


class Budget:
    """A run-wide spending cap, shared by parallel episodes. A request already in flight
    when the cap is reached still completes, so the overshoot is at most one response
    per worker."""

    def __init__(self, max_usd: float):
        self.max_usd, self.spent = max_usd, 0.0
        self.lock = threading.Lock()

    def check(self) -> None:
        with self.lock:
            if self.spent >= self.max_usd:
                raise BudgetExceeded(f"spent ${self.spent:.4f} of the ${self.max_usd:.2f} cap")

    def charge(self, usd: float) -> None:
        with self.lock:
            self.spent += usd


@dataclass
class Price:
    """USD per million tokens."""

    input: float = 0.0
    output: float = 0.0
    cache_write: float | None = None
    cache_read: float | None = None

    def cost(self, usage: dict) -> float:
        write = self.input * 1.25 if self.cache_write is None else self.cache_write
        read = self.input * 0.1 if self.cache_read is None else self.cache_read
        return (usage.get("input_tokens", 0) * self.input + usage.get("output_tokens", 0) * self.output
                + usage.get("cache_write_tokens", 0) * write + usage.get("cache_read_tokens", 0) * read) / 1e6


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class Step:
    """One model response: its visible text, the tool calls it made, and token usage."""

    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    raw: object = None


def system_prompt(anchor: Anchor, instructions: str | None) -> str:
    """Identical for every model. Hosts state the date, so the preamble does too."""

    preamble = (f"You are an assistant connected to the user's Timebox account through the tools provided. "
                f"Today is {anchor.date:%A} {anchor.date.day} {anchor.date:%B %Y}.")
    return preamble + (f"\n\n{instructions}" if instructions else "")


def mcp_call(url: str, name: str, arguments: dict) -> tuple[str, bool, dict | None]:
    """Run one tool through the MCP proxy. Returns the text the model sees, whether it
    failed, and the structured result. Structured results are sent as JSON text."""

    try:
        response = httpx.post(url, headers=RPC_HEADERS, timeout=120, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
        reply = response.json()
    except (httpx.HTTPError, json.JSONDecodeError) as exc:
        raise HarnessError(f"MCP proxy request failed: {exc}") from exc
    if "error" in reply:
        return f"Error: {reply['error'].get('message', reply['error'])}", True, None
    result = reply["result"]
    structured = result.get("structuredContent")
    if structured is not None and not result.get("isError"):
        return json.dumps(structured, ensure_ascii=False), False, structured
    text = "\n".join(part.get("text", "") for part in result.get("content", []) if part.get("type") == "text")
    return text, bool(result.get("isError")), None


class ApiAgent:
    def __init__(self, provider, price: Price, budget: Budget | None, mcp_url: str, transcript):
        self.provider, self.price, self.budget, self.mcp_url, self.transcript = (
            provider, price, budget, mcp_url, transcript)

    def log(self, entry: dict) -> None:
        with self.transcript.open("a") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    def send(self, text: str, deadline: float) -> Turn:
        turn, texts = Turn(), []
        self.log({"benchmark_user": text})
        self.provider.user(text)
        for _ in range(MAX_ROUNDS):
            if time.monotonic() > deadline:
                turn.timed_out = True
                break
            if self.budget:
                self.budget.check()
            step = self.provider.step()
            cost = self.price.cost(step.usage)
            add_usage(turn.usage, {**step.usage, "cost_usd": cost})
            if self.budget:
                self.budget.charge(cost)
            self.log({"model": step.raw, "usage": step.usage, "cost_usd": cost})
            if step.text.strip():
                texts.append(step.text)
            if not step.calls:
                break
            results = []
            for tool_call in step.calls:
                turn.tools.append(tool_call.name)
                output, failed, structured = mcp_call(self.mcp_url, tool_call.name, tool_call.arguments)
                self.log({"tool": tool_call.name, "arguments": tool_call.arguments, "error": failed,
                          "output": output[:4000]})
                results.append((tool_call, output, failed, structured))
            self.provider.results(results)
        turn.text = "\n\n".join(texts)
        return turn


class ReplayProvider:
    """Plays a case's probe as if it were the model: its answer text and one tool call
    per step. It ignores what the user says, so it checks the harness, not a model."""

    def __init__(self, probe: list[list[dict]], template: Template, env):
        self.probe, self.template, self.env = probe, template, env
        self.turn, self.queue, self.latest, self.count = -1, [], {}, 0

    def resolve(self, value):
        return resolve(value, self.template.anchor, self.template.ids, self.env.now)

    def user(self, text: str) -> None:
        self.turn += 1
        self.queue = list(self.probe[self.turn]) if self.turn < len(self.probe) else [{"say": "OK."}]

    def step(self) -> Step:
        said = []
        while self.queue:
            item = self.queue.pop(0)
            if "say" in item:
                said.append(self.resolve(item["say"]))
                continue
            self.count += 1
            args = _fill(self.resolve(item.get("args", {})), self.latest)
            return Step(text="\n".join(said), calls=[ToolCall(f"replay_{self.count}", item["call"], args)])
        return Step(text="\n".join(said))

    def results(self, results) -> None:
        for tool_call, _output, failed, structured in results:
            if not failed:
                self.latest[tool_call.name] = structured


PROVIDERS = ("anthropic", "openai", "replay")
KEY_VARIABLES = {"anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"), "openai": ("OPENAI_API_KEY",)}


def price_for(provider: str, model: str, override: tuple[float, ...] | None) -> Price | None:
    """The model's price, or None when it is unknown and no --price was given."""

    if provider == "replay":
        return Price()
    if override:
        return Price(*override)
    if provider == "anthropic" and model in ANTHROPIC_PRICES:
        return Price(*ANTHROPIC_PRICES[model])
    return None


def factory(provider: str, model: str, catalog: dict, template: Template, price: Price, budget: Budget | None):
    """An agent factory for ``runner.run``: a new conversation per episode, one shared client."""

    system = system_prompt(template.anchor, catalog.get("instructions"))
    if provider == "replay":
        from scripts.mcp_benchmark.cases import load_probes

        probes = load_probes()
        build = lambda case, env: ReplayProvider(probes[case["id"]], template, env)  # noqa: E731
    elif provider == "anthropic":
        import anthropic

        from scripts.mcp_benchmark.api_anthropic import AnthropicProvider

        client = anthropic.Anthropic(max_retries=4)
        build = lambda case, env: AnthropicProvider(model, system, catalog["tools"], client)  # noqa: E731
    else:
        import openai

        from scripts.mcp_benchmark.api_openai import OpenAIProvider

        client = openai.OpenAI(max_retries=4)
        build = lambda case, env: OpenAIProvider(model, system, catalog["tools"], client)  # noqa: E731

    def make_agent(case, env, transcript):
        return ApiAgent(build(case, env), price, budget, env.mcp_url, transcript)

    return make_agent
