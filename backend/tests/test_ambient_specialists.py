import json
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.models.assistant import AssistantAmbientTurn
from app.models.battle_plan import Task
from app.services import assistant_agent, assistant_ambient, assistant_commands, assistant_storage
from app.services.assistant_specialists import PAGES, SPECIALISTS
from tests.test_ambient_conversations import ambient, submit
from tests.test_ambient_runtime import reply
from tests.test_ambient_undo import task_type_id as task_type_id
from tests.test_assistant import decode
from tests.test_assistant import isolated_assistant as isolated_assistant
from tests.test_assistant_domain import tool_call
from tests.test_assistant_tracking import ScriptedModel, scripted
from tests.test_habits import create

READS = {
    "battle_plan": ("read_tasks", {"mode": "search"}),
    "day": ("read_activity", {}),
    "habits": ("read_habits", {}),
    "chronicle": ("read_chronicle_month", {}),
    "trends": ("read_activity", {"group_by": "task_type", "lane": "both", "when": "last_week"}),
    "recurring": ("read_tasks", {"mode": "series"}),
    "goals": ("read_time_goals", {}),
    "task_types": ("read_task_choices", {"kind": "task_types"}),
    "settings": ("read_settings", {}),
    "change_history": ("read_change_history", {}),
}
CAPABILITIES = ["ambient_v1", "activity_cards_v1", "planning_proposal_v1", "domain_proposals_v1", "tracking_proposal_v1",
                "tracking_proposal_v2"]
CREATE = {"operations": [{"op": "create_task", "ref": "book", "title": "Book hotel"}]}
PROJECT = {"change": {"action": "create_project", "name": "Travel"}}
TYPE = {"change": {"action": "create_task_type", "path": "Travel"}}


@pytest.mark.parametrize("page", sorted(SPECIALISTS))
def test_each_specialist_binds_only_its_tools_and_reads_live_data(client, monkeypatch, page):
    name, arguments = READS[page]
    spec = PAGES[page]
    run = str(uuid4())
    bound, calls = [], []
    original = assistant_agent.call_model

    def bind(model, tools, **kwargs):
        bound.append({tool.name for tool in tools})
        return model

    async def record(target, messages):
        calls.append(messages)
        return await original(target, messages)

    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    monkeypatch.setattr(ScriptedModel, "bind_tools", bind)
    monkeypatch.setattr(assistant_agent, "call_model", record)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted(tool_call(name, arguments), reply("Summary"))])
    screen = {"page": page, "date": "2026-11-01", "end_date": "2026-11-30",
              "rows": [{"id": "42", "label": "Visible row"}], "selected_ids": ["42"]}
    events = decode(submit(client, ambient(client), "Summarize this view", run_id=run, screen=screen,
                           capabilities=CAPABILITIES, input_mode="voice"))
    assert [kind for kind, data in events] == ["started", "tool_started", "tool_completed", "text_delta", "completed"], events
    started, finished = events[1][1], events[2][1]
    assert started["tool"] == name
    assert started["step_id"] and started["step_id"] == finished["step_id"]
    assert finished["ok"] is True
    assert set(started) == {"run_id", "sequence", "step_id", "tool"}
    assert bound[0] == {*spec.tools, "handoff_to_internal"}
    assert events[-1][1].get("preserve_task_drafts", False) == (page not in {"day", "battle_plan"})
    assert spec.prompt in calls[0][0].content and "Visible row" in str(calls[0])
    result = calls[1][-1]
    assert result.type == "tool" and result.name == name and "error" not in json.loads(result.content)
    with Session(get_engine()) as db:
        turn = db.get(AssistantAmbientTurn, run)
        assert turn.destination == page and turn.screen["rows"] == screen["rows"]


@pytest.mark.parametrize("page,tool,arguments,event", [
    ("battle_plan", "propose_task_changes", CREATE, "task_proposal"),
    ("battle_plan", "propose_planning_change", PROJECT, "planning_proposal"),
    ("task_types", "propose_planning_change", TYPE, "planning_proposal"),
    ("recurring", "propose_task_changes", None, "task_proposal"),
    ("goals", "propose_time_goal", {"action": "create", "task_type_path": "Reading", "target_minutes": 30}, "domain_proposal"),
    ("settings", "propose_setting", {"setting": "focus_keep_awake", "enabled": True}, "domain_proposal"),
])
def test_page_change_is_one_review_not_a_save(client, monkeypatch, task_type_id, page, tool, arguments, event):
    if page == "recurring":
        arguments = {"operations": [{"op": "pause_series", "series_id": create(client)}]}
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    model = scripted(tool_call(tool, arguments), reply("Confirm below."))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [model])
    events = decode(submit(client, ambient(client), "Make this change", screen={"page": page},
                           tracking_mode="review_later", device_settings={"focus_keep_awake": False},
                           capabilities=CAPABILITIES))
    assert [kind for kind, data in events if not kind.startswith("tool_")] == ["started", event, "text_delta", "completed"], events
    assert next(data for kind, data in events if kind == event)["proposal_id"]


def test_battle_plan_draft_survives_navigation_and_an_unrelated_question(client, monkeypatch):
    models = iter([
        scripted(tool_call("propose_task_changes", CREATE), reply("Review the task below.")),
        scripted(tool_call("read_settings", {}), reply("Here are your preferences.")),
    ])
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [next(models)])
    key = ambient(client)
    events = decode(submit(client, key, "Add a task to book a hotel", screen={"page": "battle_plan"},
                           capabilities=[*CAPABILITIES, "answer_reset_v1"]))
    proposal, = [data for kind, data in events if kind == "task_proposal"]
    assert events[-1][0] == "completed" and not any(kind == "handoff" for kind, data in events)
    async def decide(message, screen, references, local_logit=None):
        return assistant_ambient.Route("settings", message == "Open Settings")

    monkeypatch.setattr(assistant_ambient, "decide", decide)
    for page, question in [("battle_plan", "Open Settings"), ("settings", "What are my preferences?")]:
        events = decode(submit(client, key, question, screen={"page": page}, capabilities=CAPABILITIES))
        assert events[-1][0] == "completed" and events[-1][1]["preserve_task_drafts"]
    with Session(get_engine()) as db:
        assert db.scalar(select(Task.id)) is None
    url = f"/assistant/task-proposals/{proposal['proposal_id']}/confirm"
    body = {"revision": 1, "operation_id": proposal["operation_id"], "submission_id": str(uuid4())}
    for _ in range(2):
        assert client.post(url, json=body).status_code == 200
    with Session(get_engine()) as db:
        assert db.scalars(select(Task.title)).all() == ["Book hotel"]


@pytest.mark.parametrize("page,tool,arguments", [
    ("battle_plan", "propose_planning_change", TYPE),
    ("task_types", "propose_planning_change", PROJECT),
    ("recurring", "propose_task_changes", CREATE),
    ("recurring", "read_tasks", {"mode": "search", "planning_date": "2026-12-13"}),
    ("day", "propose_task_changes", {"operations": [{"op": "pause_series", "series_id": 1}]}),
    ("trends", "propose_task_changes", CREATE),
    ("chronicle", "propose_planning_change", PROJECT),
    ("change_history", "propose_setting", {"setting": "focus_keep_awake", "enabled": True}),
])
def test_disallowed_calls_are_rejected_before_dispatch(client, monkeypatch, page, tool, arguments):
    results = []
    original = assistant_agent.call_model

    async def record(target, messages):
        if messages[-1].type == "tool":
            results.append(json.loads(messages[-1].content))
        return await original(target, messages)

    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    monkeypatch.setattr(assistant_agent, "call_model", record)
    model = scripted(tool_call(tool, arguments), reply("Not available here."))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [model])
    events = decode(submit(client, ambient(client), "Try it", screen={"page": page}, capabilities=CAPABILITIES))
    assert events[-1][0] == "completed" and not any(kind.endswith("proposal") for kind, data in events), events
    assert len(results) == 1 and results[0]["error"].startswith(("Invalid ", "Batch not executed")), results


def test_router_gets_bounded_prior_rows_not_current_screen_contents(client, monkeypatch):
    previous = {"page": "goals", "rows": [{"id": str(index), "label": "a" * 120} for index in range(30)]}
    current = {"page": "trends", "date": "2026-10-01", "end_date": "2026-10-31", "rows": [{"id": "9", "label": "Private"}]}

    async def route(url, key, payload, timeout):
        state = payload["state"]
        assert state["origin"] == {"page": "trends", "date": "2026-10-01", "end_date": "2026-10-31"}
        if "stay" in payload["questions"]:
            assert "references" not in state
        else:
            assert len(state["references"]["rows"]) == 20 and len(state["references"]["rows"][0]["label"]) == 100
        choices = {"stay": "route", "destination": "battle_plan", "action": "act", "day": "none"}
        return {"answers": {q: {"type": "choice", "confidence": 1, "choice": choices[q]} for q in payload["questions"]}}

    monkeypatch.setattr(get_settings(), "subq_api_key", "test")
    monkeypatch.setattr(assistant_commands, "_request", route)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [
        scripted(tool_call("propose_task_changes", CREATE), reply("Confirm below."))])
    monkeypatch.setattr(assistant_storage, "previous_screen", lambda key: (previous, None, None))
    events = decode(submit(client, ambient(client), "Add a task to book a hotel", screen=current, capabilities=CAPABILITIES))
    assert events[1][1]["page"] == "battle_plan"
    assert [kind for kind, data in events if not kind.startswith("tool_")] == [
        "started", "navigation", "task_proposal", "text_delta", "completed"]
