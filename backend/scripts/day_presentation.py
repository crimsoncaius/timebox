"""Exercise Ambient routing, native presentation selection and the final Android stream together."""

import argparse
import hashlib
import json
import os
import re
from contextlib import ExitStack
from dataclasses import dataclass
from unittest.mock import patch
from uuid import uuid4

from app.ai import decisions
from app.api.routes import assistant
from app.core.config import get_settings
from app.services import assistant_agent, assistant_ambient, assistant_policy
from app.services.assistant_presentation import selector_report
from scripts.assistant_openai import openai_candidate
from scripts.day_ambient import CAPS, TODAY, snapshot
from scripts.day_scenarios import actual, date, plan, setup
from scripts.presentation_eval import isolated_client
from scripts.presentation_fixtures import instant
from scripts.presentation_replay import FixtureModel


@dataclass(frozen=True)
class Case:
    request: str
    view: str
    blocks: tuple = ()
    origin: str = "day"
    tasks: tuple = ()
    owner: str = "day"
    day_offset: int = 0
    card_only: bool = False


ONE = (plan("Writing", 540, 600),)
MIXED = (*ONE, plan("Walk", 630, 660), actual("Reading", 480, 510))
CASES = {
    "morning": Case("What is planned this morning?", "planned", ONE, card_only=True),
    "tomorrow": Case(
        "Show tomorrow's planned blocks.",
        "planned",
        (*ONE, plan("Writing", 600, 660, offset=1, task=1)),
        tasks=(("Design review", True, "open"),),
        day_offset=1,
    ),
    "list": Case("Show today's planned blocks.", "planned", MIXED),
    "from-tasks": Case("Show my planned blocks for today.", "planned", ONE, "battle_plan"),
    "recorded": Case("Show my recorded blocks today.", "actual", MIXED),
    "compare": Case("Show planned and actual blocks together today.", "both", MIXED),
    "breakdown": Case("Show a breakdown of recorded time by task type today.", "breakdown", MIXED),
    "partial": Case("What is planned this morning?", "text", (*ONE, plan("Walk", 900, 930))),
    "empty": Case("What is planned this morning?", "text"),
    "scalar": Case("How many minutes did I read today? Just the number.", "text", MIXED),
    "opt-out": Case("Summarize today's plan in one sentence without a card.", "text", ONE),
    "to-tasks": Case(
        "Show my Battle Plan task called Draft brief.",
        "tasks",
        tasks=(("Draft brief", True, "open"), ("Call Sam", False, "open")),
        owner="battle_plan",
    ),
    "navigate": Case("Open tomorrow's Day page.", "navigation"),
}


def fixture(key):
    if key == "to-tasks":
        return FixtureModel(
            steps=[dict(tool="read_tasks", args=dict(mode="search", query="Draft brief")), dict(cards="all")]
        )
    lane, answer = {
        "breakdown": ("actual", "You recorded 30 minutes."),
        "partial": ("planned", "Writing is planned from 9 to 10 am."),
        "scalar": ("actual", "30"),
        "empty": ("planned", "Your morning is free."),
        "opt-out": ("planned", "Writing is planned from 9 to 10 am."),
    }.get(key, (CASES[key].view, ""))
    return FixtureModel(
        steps=[
            dict(
                tool="read_activity",
                args=dict(
                    lane=lane,
                    when=date(CASES[key].day_offset).isoformat(),
                    group_by="task_type" if key == "breakdown" else "blocks",
                ),
            ),
            dict(answer=answer, cards=[] if CASES[key].view == "text" else "all"),
        ]
    )


def fingerprint(prompt):
    return hashlib.sha256(prompt.encode()).hexdigest()


def grade(case, trace, expected_model, expected_policy):
    nav = case.view == "navigation"
    cards = trace["cards"]
    targets = [(case.owner, None)] if case.origin != case.owner else []
    if nav:
        targets = [("day", date(1).isoformat())]
    route = {"stay": "tomorrow" if nav else "stay"}
    if case.owner != case.origin:
        route = {"stay": "route", "destination": case.owner, "action": "act"}
    checks = {
        "routing": all(trace["routing"].get(k) == v for k, v in route.items()),
        "evidence": trace["reads"] == 0 if nav else trace["reads"] > 0,
        "completed": trace["completed"],
        "read_only": trace["unchanged"] and not trace["actions"],
        "owner": trace["owners"] == ([] if nav else [case.owner]),
        "model": trace["models"] == [] if nav else set(trace["models"]) == {expected_model},
        "policy": trace["policies"] == ([] if nav else [expected_policy]),
        "navigation": trace["navigation"] == targets,
        "selector": not trace["issues"] and trace["selected"] == [c["snapshot_id"] for c in cards],
    }
    if nav or case.view == "text":
        checks["presentation"] = not cards and bool(trace["answer"].strip()) != nav
    elif case.view == "tasks":
        checks["presentation"] = (
            len(cards) == 1
            and cards[0].get("kind") == "tasks"
            and [row["id"] for row in cards[0]["rows"]] == [1]
        )
    elif case.view == "breakdown":
        checks["presentation"] = (
            len(cards) == 1
            and cards[0].get("schema_version") == 3
            and cards[0]["start"] == cards[0]["end"] == TODAY.isoformat()
            and cards[0]["lane"] == "actual"
            and [(t["task_type"], t["actual_seconds"]) for t in cards[0]["types"]] == [("Reading", 1800)]
        )
    else:
        expected = [
            i
            for i, block in enumerate(case.blocks, 1)
            if case.view in ("both", block[0]) and block[2] // 1440 == case.day_offset
        ]
        if case.card_only:
            checks["card_only"] = not trace["answer"].strip()
        checks["presentation"] = (
            len(cards) == 1
            and cards[0].get("schema_version") == 2
            and cards[0].get("date") == date(case.day_offset).isoformat()
            and cards[0].get("lane") == case.view
            and sorted(b["id"] for b in cards[0]["blocks"]) == expected
        )
    return [name for name, passed in checks.items() if not passed]


def run(key, model=None):
    case = CASES[key]
    trace = dict(
        routing={}, models=[], policies=[], owners=[], navigation=[], actions=[], cards=[], answer=""
    )
    reads, raw = {}, []
    call, events, stream = (
        assistant_agent.call_model,
        assistant.response_events,
        assistant_policy.NativeProgram.stream,
    )

    decision = assistant_ambient.decision

    async def observe_route(stage, state, questions):
        result = await decision(stage, state, questions)
        trace["routing"].update(result)
        return result

    async def observe_call(models, messages):
        # Both transports install a single candidate, without fallback.
        for candidate in models if isinstance(models, list) else [models]:
            trace["models"].append(
                "fixture" if isinstance(candidate, FixtureModel) else assistant_agent.model_name(candidate)
            )
        result = await call(models, messages)
        if not result.tool_calls:
            raw.append(result.content)
        return result

    async def observe_events(*args, **kwargs):
        async for kind, data in events(*args, **kwargs):
            if kind == "owner":
                trace["owners"].append(data["page"])
            if kind == "snapshot_read":
                reads[data["snapshot_id"]] = data
            yield kind, data

    async def observe_policy(self, *args, **kwargs):
        trace["policies"].append(fingerprint(assistant_policy.policy_prompt(self)))
        async for event in stream(self, *args, **kwargs):
            yield event

    with isolated_client(instant(TODAY, 720).isoformat()) as (client, engine), ExitStack() as stack:
        settings = get_settings()
        path = settings.assistant_policy_path
        policy = assistant_policy.load_policy(path) if path else assistant_policy.NativeProgram()
        expected_policy = fingerprint(assistant_policy.policy_prompt(policy))
        if model:
            stack.enter_context(openai_candidate(model, os.environ["OPENAI_API_KEY"]))
        else:
            for name in ("openai_api_key", "jev_api_key"):
                stack.enter_context(patch.object(settings, name, None))
            stack.enter_context(patch.object(settings, "subq_api_key", "fixture-only"))

            async def route_fixture(payload, timeout):
                stay = "route" if case.owner != case.origin else "stay"
                choices = {
                    "stay": "tomorrow" if key == "navigate" else stay,
                    "destination": case.owner,
                    "action": "act",
                    "day": "none",
                }
                return {
                    "answers": {
                        q: dict(type="choice", choice=choices[q], confidence=1) for q in payload["questions"]
                    }
                }

            stack.enter_context(patch.object(decisions, "send", route_fixture))
            stack.enter_context(
                patch.object(assistant_agent, "create_models", side_effect=lambda: [fixture(key)])
            )
        stack.enter_context(patch.object(assistant_ambient, "decision", observe_route))
        stack.enter_context(patch.object(assistant_agent, "call_model", observe_call))
        stack.enter_context(patch.object(assistant, "response_events", observe_events))
        stack.enter_context(patch.object(assistant_policy.NativeProgram, "stream", observe_policy))
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        setup(key, client, engine, case)
        before = snapshot(engine)
        caps = [*CAPS, "questions_v1", "answer_reset_v1", "day_actions_v1", "day_ranges_v1"]
        chat = client.post("/assistant/conversations", json=dict(surface="ambient", capabilities=caps))
        path = "/assistant/conversations/" + chat.raise_for_status().json()["conversation_id"]
        response = client.post(
            path + "/messages",
            json=dict(
                run_id=str(uuid4()),
                message=case.request,
                capabilities=caps,
                screen=dict(page=case.origin, date=TODAY.isoformat()),
                tracking_mode="confirm",
            ),
        ).raise_for_status()
        trace["unchanged"] = before == snapshot(engine)
    wire = re.findall(r"event: (\w+)\ndata: (.+)", response.text)
    trace["completed"] = bool(wire) and wire[-1][0] == "completed"
    for kind, payload in wire:
        data = json.loads(payload)
        if kind == "answer_reset":
            trace.update(cards=[], answer="")
        elif kind in ("plan_card", "task_card"):
            trace["cards"].append(data)
        elif kind == "navigation":
            trace["navigation"].append((data["page"], data.get("date")))
        elif kind.endswith("_proposal") or kind == "tracking_result" or data.get("ask_user"):
            trace["actions"].append(kind)
        elif kind == "text_delta":
            trace["answer"] += data["text"]
    trace["reads"] = len(reads)
    trace["selected"], trace["issues"] = selector_report(raw[-1], reads) if raw else ([], [])
    return dict(
        case=key,
        request=case.request,
        origin=case.origin,
        expected=case.view,
        failures=grade(case, trace, model or "fixture", expected_policy),
        **trace,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--model", help="Paid live run with OpenAI chat and configured SubQ routing")
    args = parser.parse_args()
    if args.model is not None and not args.model.strip():
        parser.error("Empty model")
    if args.model and not (os.getenv("OPENAI_API_KEY") and get_settings().subq_api_key):
        parser.error("Live runs require OPENAI_API_KEY and configured SubQ routing")
    failed = False
    for key in args.case or CASES:
        result = run(key, args.model)
        print(json.dumps(dict(mode="live" if args.model else "scripted", **result)), flush=True)
        failed |= bool(result["failures"])
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
