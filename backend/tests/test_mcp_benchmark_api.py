"""The MCP benchmark's API runner: the tool loop, both providers' message shapes, and the spending cap.

Providers run against fake clients that return real SDK response objects, so no request
leaves the machine. The replay provider covers the loop end to end against real MCP
servers (``python -m scripts.mcp_benchmark run --host api --provider replay``).
"""

import json
import time

import pytest
from anthropic.types import Message
from openai.types.responses import Response

from scripts.mcp_benchmark import api_agent
from scripts.mcp_benchmark.api_agent import ApiAgent, Budget, BudgetExceeded, Price, Step, ToolCall
from scripts.mcp_benchmark.api_anthropic import AnthropicProvider
from scripts.mcp_benchmark.api_openai import OpenAIProvider
from scripts.mcp_benchmark.runner import StopRun

TOOLS = [{"name": "get_day", "description": "Read a day.", "inputSchema": {"type": "object", "properties": {}}}]


class FakeProvider:
    def __init__(self, steps):
        self.steps, self.seen = list(steps), []

    def user(self, text):
        self.seen.append(("user", text))

    def step(self):
        return self.steps.pop(0)

    def results(self, results):
        self.seen.append(("results", [(call.name, output, failed) for call, output, failed, _ in results]))


@pytest.fixture
def tools_reply(monkeypatch):
    calls = []

    def fake_call(url, name, arguments):
        calls.append((name, arguments))
        return ('{"day": "2026-12-02"}', False, {"day": "2026-12-02"})

    monkeypatch.setattr(api_agent, "mcp_call", fake_call)
    return calls


def test_agent_runs_tools_until_the_model_answers(tmp_path, tools_reply):
    usage = {"input_tokens": 1_000_000, "output_tokens": 0}
    provider = FakeProvider([Step(text="Checking.", calls=[ToolCall("a", "get_day", {"day": "2026-12-02"})], usage=usage),
                             Step(text="Nothing planned.", usage=usage)])
    agent = ApiAgent(provider, Price(0.1, 0.5), None, "http://mcp", tmp_path / "t.jsonl")
    turn = agent.send("What's on today?", time.monotonic() + 60)
    assert turn.tools == ["get_day"] and tools_reply == [("get_day", {"day": "2026-12-02"})]
    assert turn.text == "Checking.\n\nNothing planned."
    assert turn.usage["cost_usd"] == pytest.approx(0.2)
    assert provider.seen == [("user", "What's on today?"), ("results", [("get_day", '{"day": "2026-12-02"}', False)])]
    assert len((tmp_path / "t.jsonl").read_text().splitlines()) == 4


def test_budget_stops_the_run_before_the_next_request(tmp_path, tools_reply):
    budget = Budget(0.15)
    expensive = {"input_tokens": 1_000_000}
    provider = FakeProvider([Step(calls=[ToolCall("a", "get_day", {})], usage=expensive)] * 3)
    agent = ApiAgent(provider, Price(0.1, 0.5), budget, "http://mcp", tmp_path / "t.jsonl")
    with pytest.raises(BudgetExceeded) as raised:
        agent.send("Go", time.monotonic() + 60)
    assert isinstance(raised.value, StopRun) and budget.spent == pytest.approx(0.2) and len(provider.steps) == 1


def test_prices_count_cache_reads_and_writes():
    price = Price(1.0, 2.0)
    assert price.cost({"input_tokens": 10**6, "cache_write_tokens": 10**6, "cache_read_tokens": 10**6,
                       "output_tokens": 10**6, "reasoning_tokens": 10**6}) == pytest.approx(1 + 1.25 + 0.1 + 2)
    assert api_agent.price_for("anthropic", "claude-haiku-5-5", None) == Price(0.10, 0.50)
    assert api_agent.price_for("openai", "gpt-6-luna", None) is None
    assert api_agent.price_for("openai", "gpt-6-luna", (1.0, 4.0, 0.0, 0.1)) == Price(1.0, 4.0, 0.0, 0.1)


class FakeClient:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.messages = self.responses = self

    def create(self, **request):
        self.requests.append(json.loads(json.dumps(request, default=lambda value: value.to_dict())))
        return self.replies.pop(0)


def message(stop_reason, *content):
    return Message.model_validate({
        "id": "msg", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "stop_reason": stop_reason,
        "stop_sequence": None, "content": list(content),
        "usage": {"input_tokens": 10, "output_tokens": 5, "cache_creation_input_tokens": 100,
                  "cache_read_input_tokens": 20},
    })


def test_anthropic_provider_returns_tool_results_in_one_user_message():
    use = lambda id_: {"type": "tool_use", "id": id_, "name": "get_day", "input": {"day": "2026-12-02"}}  # noqa: E731
    client = FakeClient([message("tool_use", {"type": "text", "text": "Checking."}, use("tu_1"), use("tu_2")),
                         message("end_turn", {"type": "text", "text": "Done."})])
    provider = AnthropicProvider("claude-haiku-5-5", "SYSTEM", TOOLS, client)
    provider.user("What's on today?")
    step = provider.step()
    assert step.text == "Checking." and [call.id for call in step.calls] == ["tu_1", "tu_2"]
    assert step.usage == {"input_tokens": 10, "output_tokens": 5, "cache_write_tokens": 100, "cache_read_tokens": 20}
    provider.results([(call, "ok", index == 1, None) for index, call in enumerate(step.calls)])
    assert provider.step().text == "Done."
    request = client.requests[1]
    assert request["system"] == "SYSTEM" and request["cache_control"] == {"type": "ephemeral"}
    assert request["tools"] == [{"name": "get_day", "description": "Read a day.", "input_schema": TOOLS[0]["inputSchema"]}]
    assert "temperature" not in request and "thinking" not in request
    assert [m["role"] for m in request["messages"]] == ["user", "assistant", "user"]
    assert request["messages"][2]["content"] == [
        {"type": "tool_result", "tool_use_id": "tu_1", "content": "ok", "is_error": False},
        {"type": "tool_result", "tool_use_id": "tu_2", "content": "ok", "is_error": True},
    ]


def test_anthropic_call_cut_off_by_max_tokens_is_answered_not_run():
    client = FakeClient([message("max_tokens", {"type": "tool_use", "id": "tu_1", "name": "get_day", "input": {}})])
    provider = AnthropicProvider("claude-haiku-5-5", "SYSTEM", TOOLS, client)
    provider.user("Hi")
    assert provider.step().calls == []
    assert provider.messages[-1]["content"][0]["tool_use_id"] == "tu_1"
    assert provider.messages[-1]["content"][0]["is_error"] is True


def response(*output):
    return Response.model_validate({
        "id": "resp", "created_at": 0, "model": "gpt-6-luna", "object": "response", "parallel_tool_calls": True,
        "tool_choice": "auto", "tools": [], "status": "completed", "output": list(output),
        "usage": {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 40, "cache_write_tokens": 50},
                  "output_tokens": 10, "output_tokens_details": {"reasoning_tokens": 6}, "total_tokens": 110},
    })


def test_openai_provider_sends_items_back_with_function_outputs():
    reasoning = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque"}
    function = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "get_day",
                "arguments": '{"day": "2026-12-02"}', "status": "completed"}
    bad = {**function, "id": "fc_2", "call_id": "call_2", "arguments": "{not json"}
    text = {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": "Done.", "annotations": []}]}
    client = FakeClient([response(reasoning, function, bad), response(text)])
    provider = OpenAIProvider("gpt-6-luna", "SYSTEM", TOOLS, client)
    provider.user("What's on today?")
    step = provider.step()
    assert [(call.id, call.arguments) for call in step.calls] == [
        ("call_1", {"day": "2026-12-02"}), ("call_2", {"arguments": "{not json"})]
    assert step.usage == {"input_tokens": 10, "cache_write_tokens": 50, "cache_read_tokens": 40, "output_tokens": 10,
                          "reasoning_tokens": 6}
    provider.results([(call, "ok", False, None) for call in step.calls])
    assert provider.step().text == "Done."
    request = client.requests[1]
    assert request["instructions"] == "SYSTEM" and request["store"] is False
    assert request["tools"][0] == {"type": "function", "name": "get_day", "description": "Read a day.",
                                   "parameters": TOOLS[0]["inputSchema"], "strict": False}
    assert [item.get("type", item.get("role")) for item in request["input"]] == [
        "user", "reasoning", "function_call", "function_call", "function_call_output", "function_call_output"]
    assert request["input"][1]["encrypted_content"] == "opaque"
    assert request["input"][4] == {"type": "function_call_output", "call_id": "call_1", "output": "ok"}
