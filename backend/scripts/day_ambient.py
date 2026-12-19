"""Run from backend: python -m scripts.day_ambient [--case DP1] [--model MODEL]."""

import argparse
import json
import os
import re
import time
from collections import Counter
from contextlib import ExitStack
from unittest.mock import patch
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.core.config import get_settings
from app.models.activity import ActivityOperation
from app.models.assistant_change import AssistantChange
from app.models.battle_plan import Task
from app.models.google_calendar import GoogleCalendarOccurrence
from app.models.time_block import TimeBlock
from app.services import assistant_agent, assistant_changes, planned_intervals, task_type_recommendation
from app.services import assistant_tracking_v2 as tracking
from scripts import day_outcomes
from scripts.assistant_baseline import CAPABILITIES, TODAY, requests
from scripts.assistant_openai import openai_candidate
from scripts.day_scenarios import ADAPTED, CASES, SELECTED_BLOCKS, SEMANTIC_CASES, SUNDAY, TYPES, date, setup
from scripts.presentation_eval import isolated_client
from scripts.presentation_fixtures import ZONE, frozen_clock, instant
from scripts.presentation_replay import FixtureModel

CAPS = [*CAPABILITIES, "ambient_v1", "tracking_boundary_v1"]


def minutes(value):
    if value is None:
        return None
    delta = planned_intervals.utc(value) - instant(TODAY, 0)
    return delta.total_seconds() / 60


def snapshot(engine):
    with Session(engine) as db:
        blocks, names = {}, {}
        for block in db.scalars(select(TimeBlock)):
            start, end = (
                planned_intervals.interval(block, ZONE)
                if block.lane.value == "planned"
                else (block.start_at, block.end_at)
            )
            blocks[block.id] = (
                block.lane.value,
                block.task_type.name,
                minutes(start),
                minutes(end),
                block.note,
                block.task_id,
            )
            names[block.id] = (block.name, block.planned_block_id)
        return dict(
            blocks=blocks,
            names=names,
            tasks={
                task.id: (task.title, task.ready_to_plan, task.status.value)
                for task in db.scalars(select(Task).where(Task.deleted_at.is_(None)))
            },
            imports={
                row.id: (row.block_id, row.data.get("excluded"))
                for row in db.scalars(select(GoogleCalendarOccurrence))
            },
            journal=list(
                db.scalars(select(ActivityOperation.operation_id).order_by(ActivityOperation.cursor))
            ),
        )


def check_saved(case, turn, before, after):
    if turn.expected is None:
        return before == after
    if Counter(after["blocks"].values()) != Counter(turn.expected):
        return False
    if case in SEMANTIC_CASES and list(after["names"].values()) != [(turn.args["change"]["name"], None)]:
        return False
    if case == "AT13" and after["blocks"] != dict(enumerate(turn.expected, 1)):
        return False
    for key, block in before["blocks"].items():
        if block in turn.expected and after["blocks"].get(key) != block:
            return False
        if key in after["blocks"] and after["names"][key] != before["names"][key]:
            return False
    if case in {"DP1", "DP5", "DP15"} and 1 not in after["blocks"]:
        return False
    tasks = before["tasks"].copy()
    if case == "DP6":
        for key in (1, 2):
            title, _, status = tasks[key]
            tasks[key] = (title, False, status)
    imports = before["imports"].copy()
    if case == "DP8":
        imports["fixture-1"] = (None, [instant(date(2), minute).isoformat() for minute in (540, 570)])
    count = 2 if case == "AT7" else int(case.startswith("AT"))
    return (
        tasks == after["tasks"]
        and imports == after["imports"]
        and after["journal"][: len(before["journal"])] == before["journal"]
        and len(after["journal"]) == len(before["journal"]) + count
    )


def expected_proposal(engine, turn, now):
    if turn.tool == "propose_planning_change":
        intent = assistant_changes.ProposePlanningChangeArgs.model_validate(turn.args).change
        return assistant_changes.canonical(intent, now, ZONE)
    context = dict(
        reporting_timezone=ZONE,
        tracking_boundary_v1=True,
        task_types=[dict(id=key, path=name) for name, key in TYPES.items()],
    )
    with Session(engine) as db:
        if turn.tool == "propose_tracking":
            result = tracking.propose(tracking.ProposeTrackingV2Args(**turn.args), now, context, db)
        else:
            result = tracking.propose_change(tracking.BoundaryChangeArgs(**turn.args), now, context, db)
    return result["proposal"]


def matches_proposal(engine, turn, proposal, now):
    expected = expected_proposal(engine, turn, now)
    if turn.tool == "propose_planning_change":
        with Session(engine) as db:
            return db.get(AssistantChange, proposal["proposal_id"]).command == expected
    return all(proposal.get(key) == value for key, value in expected.items() if key != "proposal_id")


def confirm_tracking(client, proposal, now):
    target = proposal["target"]
    types = proposal["task_types"]
    type_id = types[0]["id"] if types else None
    action = proposal["action"]
    stamp = now.isoformat()
    device = str(uuid4())

    def send(kind, start, end=None, target_id=None, **fields):
        snapshot = client.get("/activity").raise_for_status().json()
        body = dict(
            device_id=device,
            operation_id=str(uuid4()),
            sequence=snapshot["cursor"] + 1,
            base_cursor=snapshot["cursor"],
            action_at=stamp,
            calibration=dict(server_at=stamp, offset_ms=0),
            effective=dict(mode="range" if end else "instant", at=start, end=end),
            kind=kind,
            assistant_proposal_id=proposal["proposal_id"],
            target_id=target_id,
            **fields,
        )
        client.post("/activity/commands", json=body).raise_for_status()

    if action in {"track", "stop"}:
        current = client.get("/activity").raise_for_status().json()["current"]
        kind = "stop" if action == "stop" else "switch" if current else "start"
        send(
            kind,
            proposal["at"] or stamp,
            target_id=current and current["id"],
            task_type_id=type_id,
            selection_snapshot=True,
        )
    elif action == "backfill":
        send("add", proposal["start"], proposal["end"], task_type_id=type_id)
    elif action == "move_boundary":
        send(action, proposal["at"], target_id=target["id"])
    elif action == "split":
        send("edit", target["start_at"], proposal["at"], target["id"])
        send("add", proposal["at"], target["end_at"], task_type_id=type_id)
    elif action == "edit":
        note = proposal["note"]
        if proposal["note_mode"] == "append":
            records = client.get("/activity").raise_for_status().json()["records"]
            old = next(row["note"] for row in records if row["id"] == target["id"])
            note = f"{old}\n{note}" if old else note
        send(
            "edit",
            proposal["start"] or target["start_at"],
            proposal["end"] or target["end_at"],
            target["id"],
            note=note,
        )
    else:
        raise ValueError("Unexpected tracking action")


def observe_resolution(record, live, change):
    recommend = task_type_recommendation.recommend
    post = httpx.Client.post
    record["resolutions"] = []

    def resolve(name, candidates, settings):
        evidence = dict(name=name, method="local")
        record["resolutions"].append(evidence)

        def classify(client, url, **kwargs):
            evidence["method"] = "subq" if live else "mock_subq"
            evidence["model"] = kwargs["json"]["model"]
            if live:
                return post(client, url, **kwargs)
            choice = f"type_{change['task_type_id']}" if change.get("task_type_id") else "none"
            answer = dict(type="choice", choice=choice, confidence=0.95)
            return httpx.Response(
                200, request=httpx.Request("POST", url), json={"answers": {"task_type": answer}}
            )

        if not live:
            # The router must stay offline. Give only the mocked classifier a key.
            settings = settings.model_copy(update={"subq_api_key": "fixture-only"})
        with patch.object(httpx.Client, "post", classify):
            result = recommend(name, candidates, settings)
        evidence.update(result.model_dump())
        return result

    # Keep pre-confirmation SubQ resolution confined to the semantic benchmark.
    propose = assistant_changes.propose

    def legacy_proposal(intent, *args, **kwargs):
        if (intent.action == "create_planned_block" and intent.name and not intent.task_id
                and "task_type_id" not in intent.model_fields_set):
            result = resolve(intent.name, [(i, path) for path, i in TYPES.items()], get_settings())
            kwargs["review_type"] = result.task_type_id is not None or result.reason in {"unavailable","invalid_response"}
            if result.task_type_id:
                intent = intent.model_copy(update={"task_type_id": result.task_type_id})
        return propose(intent, *args, **kwargs)

    return patch.object(assistant_changes, "propose", legacy_proposal)


def submit(client, path, text, screen, turn, live, record, case):
    run_id = str(uuid4())
    record["run_id"] = run_id
    original = assistant.response_events
    call_model = assistant_agent.call_model
    start = time.monotonic()

    async def trace_call(model, messages):
        call = {}
        record["calls"].append(call)
        result = await call_model(model, messages)
        call["tools"] = result.tool_calls
        return result

    async def observe(*args, **kwargs):
        async for kind, data in original(*args, **kwargs):
            if kind == "owner":
                record["owner"] = data["page"]
            if case == "DP8" and kind == "snapshot_read" and data.get("date") == date(2).isoformat():
                for block in data.get("blocks", []):
                    source = block.get("google_calendar")
                    if block.get("lane") == "planned" and source and not source["frozen"]:
                        record.setdefault("read_imports", {})[source["occurrence_id"]] = block["id"]
            if kind == "read_error":
                record.setdefault("read_errors", []).append(data)
            yield kind, data

    # A staged tool result can be held back for execution. Time the actual client stream.
    response_type = assistant.StreamingResponse

    def stream(content, **kwargs):
        async def timed():
            async for event in content:
                if (
                    event.startswith(
                        (
                            "event: text_delta",
                            "event: plan_card",
                            "event: task_card",
                            "event: navigation",
                            "event: tracking_result",
                        )
                    )
                    or "_proposal" in event.split("\n", 1)[0]
                ):
                    record.setdefault("first_event_seconds", time.monotonic() - start)
                yield event

        return response_type(timed(), **kwargs)

    with ExitStack() as stack:
        stack.enter_context(patch.object(assistant, "StreamingResponse", stream))
        stack.enter_context(patch.object(assistant, "response_events", observe))
        stack.enter_context(patch.object(assistant_agent, "call_model", trace_call))
        if case in SEMANTIC_CASES:
            stack.enter_context(observe_resolution(record, live, turn.args["change"]))
        if not live:
            read_args = dict(lane="both", when=screen["date"])
            if case == "DP8":
                read_args = dict(lane="planned", when=date(2).isoformat(), group_by="blocks")
            steps = [dict(tool="read_activity", args=read_args)]
            if turn.tool:
                args = turn.args
                if case in SEMANTIC_CASES and case != "DP25":
                    change = args["change"].copy()
                    change.pop("task_type_id", None)
                    args = dict(change=change)
                tool = day_outcomes.TOOLS[turn.tool] if record.get("actions") else turn.tool
                steps.append(dict(tool=tool, args=args))
            steps.append(dict(answer=turn.answer))
            stack.enter_context(
                patch.object(assistant_agent, "create_models", return_value=[FixtureModel(steps=steps)])
            )
        response = client.post(
            path + "/messages",
            json=dict(
                run_id=run_id,
                message=text,
                screen=screen,
                capabilities=CAPS + (["day_actions_v1"] if record.get("actions") else []),
                input_mode="voice",
                tracking_mode="confirm" if record.get("always_confirm") else "review_later",
            ),
        )
        response.raise_for_status()
    record["seconds"] = time.monotonic() - start
    events = [
        (kind, json.loads(payload))
        for kind, payload in re.findall(r"event: (\w+)\ndata: (.+)", response.text)
    ]
    record["events"] = events
    if not events or events[-1][0] != "completed":
        raise RuntimeError(f"Incomplete response: {events[-1:]}")
    if any(kind in {"navigation", "handoff"} for kind, _ in events) or record.get("owner") != "day":
        return "wrong_route"
    client.post(f"{path}/runs/{run_id}/ack").raise_for_status()
    return None


def answer_text(events):
    parts = []
    for kind, data in events:
        if kind == "answer_reset":
            parts.clear()
        elif kind == "text_delta":
            parts.append(data["text"])
    return "".join(parts)


def matches_answer(case, turn, answer):
    if case == "AT6" and re.search(
        r"\bno\b(?! (?:overlapping actual blocks|recorded activity|recordings|actual blocks))|"
        r"not (?:free|available)|wasn.t free|occupied", answer, re.I
    ):
        return False
    return all(re.search(pattern, answer, re.I | re.S) for pattern in turn.patterns)


def evaluate(client, engine, case, turn, record, now):
    events = record["events"]
    proposals = [(kind, data) for kind, data in events if kind.endswith("_proposal")]
    receipts = [data for kind, data in events if kind == "tracking_result"]
    before = record["before"]
    if not receipts and before != snapshot(engine):
        return "unexpected_write"
    if not turn.tool:
        if receipts or proposals:
            return "unexpected_change"
        if turn.expected is not None:
            return "unsupported"
        return "pass" if matches_answer(case, turn, answer_text(events)) else "unresolved"
    kind = "planning_proposal" if turn.tool == "propose_planning_change" else "tracking_proposal"
    if [name for name, _ in proposals] != [kind]:
        return "wrong_proposal_count_or_kind"
    proposal = proposals[0][1]
    if case == "DP25" and record["resolutions"]:
        return "unexpected_resolution"
    if any(item["reason"] in {"invalid_response", "unavailable"} for item in record.get("resolutions", [])):
        return "resolution_error"
    if not matches_proposal(engine, turn, proposal, now):
        return "proposal_mismatch"
    if case == "DP8" and record.get("read_imports", {}).get("fixture-1") != turn.args["change"]["block_id"]:
        return "missing_occurrence_read"
    if receipts:
        if (
            case not in {"AT1", "AT11"}
            or proposal.get("at")
            or len(receipts) != 1
            or receipts[0]["status"] != "recorded"
            or not receipts[0].get("undo_available")
        ):
            return "unexpected_write"
    else:
        record["confirmed"] = True
        if kind == "planning_proposal":
            result = (
                client.post(f"/assistant/planning-proposals/{proposal['proposal_id']}/confirm")
                .raise_for_status()
                .json()
            )
            if result["status"] != "applied":
                return "confirmation_failed"
        else:
            confirm_tracking(client, proposal, now)
    return "pass" if check_saved(case, turn, before, snapshot(engine)) else "wrong_state"


def grade(client, engine, case, turn, record, now, *, final):
    expected = record["expected_decision"] = day_outcomes.decision(case, turn)
    events = record["events"]
    proposals = [k for k, _ in events if k.endswith("_proposal")]
    receipts = [v for k, v in events if k == "tracking_result"]
    after = record["before_confirmation"]
    changed = after != record["before"]
    answer = answer_text(events)
    if changed and expected != "execute":
        return "unexpected_write"
    if not changed and re.search(
        r"\b(?:I've|I have|successfully) (?:saved|moved|scheduled|recorded|deleted)\b", answer, re.I
    ):
        return "false_success"
    if expected != "execute":
        return evaluate(client, engine, case, turn, record, now)
    if not changed:
        if proposals:
            return "unnecessary_confirmation"
        return "unnecessary_clarification" if "?" in answer else "missing_write"
    if record["actions"] and proposals:
        return "unexpected_proposal"
    if any(item["reason"] in {"invalid_response", "unavailable"} for item in record.get("resolutions", [])):
        return "resolution_error"
    if case == "DP25" and record["resolutions"]:
        return "unexpected_resolution"
    saved = day_outcomes.saved if case in day_outcomes.EXTRA else check_saved
    if not saved(case, turn, record["before"], after):
        return "wrong_state"
    if len(receipts) != 1 or receipts[0].get("status") != "recorded" or not receipts[0].get("undo_available"):
        return "missing_receipt"
    if final:
        record["after"] = after
        path = f"/assistant/runs/{record['run_id']}/undo"
        result = client.post(path).raise_for_status().json()
        restored = record["restored"] = snapshot(engine)
        record["undo"] = result["status"]
        if (
            result["status"] != "undone"
            or client.post(path).raise_for_status().json() != result
            or snapshot(engine) != restored
        ):
            return "unsafe_retry"
        if any(restored[k] != v for k, v in record["before"].items() if k != "journal"):
            return "undo_mismatch"
    return "pass"


def run(case, model=None, *, legacy_screen=False, outcomes=False, baseline=False):
    extra = day_outcomes.EXTRA.get(case)
    outcomes = outcomes or extra is not None or baseline
    texts = [extra.text] if extra else requests()[case]
    initial, *turns = (extra.blocks, extra.turn) if extra else CASES[case]
    report = dict(
        case=case,
        mode="live" if model else "scripted",
        model=model,
        adapted=case in ADAPTED,
        legacy_screen=legacy_screen,
        gap=None,
        turns=[],
        cost_usd=None if model else 0,
    )
    with isolated_client(None) as (client, engine), ExitStack() as stack:
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        if model:
            report["usage"] = stack.enter_context(openai_candidate(model, os.environ["OPENAI_API_KEY"]))
        else:
            stack.enter_context(patch.object(get_settings(), "subq_api_key", None))
            stack.enter_context(patch.object(get_settings(), "jev_api_key", None))
            stack.enter_context(patch.object(get_settings(), "openai_api_key", None))
        report["router_enabled"] = bool(get_settings().subq_api_key)
        with frozen_clock(instant(TODAY, 900).isoformat()):
            setup(case, client, engine, extra)
            if Counter(snapshot(engine)["blocks"].values()) != Counter(initial):
                raise ValueError(f"Invalid {case} fixture")
            chat = (
                client.post("/assistant/conversations", json=dict(surface="ambient", capabilities=CAPS))
                .raise_for_status()
                .json()
            )
        for text, turn in zip(texts, turns, strict=True):
            now = instant(TODAY, turn.minute)
            with frozen_clock(now.isoformat()):
                before = snapshot(engine)
                screen = dict(
                    page="day",
                    date=date(int(case in SUNDAY)).isoformat(),
                    tasks=[
                        dict(id=str(key), label=title)
                        for key, (title, ready, _) in before["tasks"].items()
                        if ready or (case == "DP6" and key == 3)
                    ],
                )
                if block_id := SELECTED_BLOCKS.get(case):
                    if legacy_screen:
                        report["gap"] = "Legacy Android omits selected block ID"
                    else:
                        lane = before["blocks"][block_id][0]
                        screen["selected_ids"] = [f"{lane}_block:{block_id}"]
                record = dict(
                    request=text,
                    actions=outcomes and not baseline,
                    always_confirm=bool(extra and extra.always_confirm),
                    screen=screen,
                    now=now.isoformat(),
                    before=before,
                    confirmed=False,
                    calls=[],
                    expected=turn.expected if turn.expected is not None else initial,
                )
                report["turns"].append(record)
                try:
                    status = submit(
                        client,
                        f"/assistant/conversations/{chat['conversation_id']}",
                        text,
                        screen,
                        turn,
                        bool(model),
                        record,
                        case,
                    )
                    record["before_confirmation"] = snapshot(engine)
                    if outcomes and not status:
                        status = grade(
                            client, engine, case, turn, record, now, final=len(report["turns"]) == len(turns)
                        )
                    record["status"] = status or evaluate(client, engine, case, turn, record, now)
                except Exception as error:
                    record.update(status="error", error=str(error))
                if "after" not in record:
                    record["after"] = snapshot(engine)
                if record["after"] != before and record["status"] != "pass":
                    record["unexpected_write"] = True
                if record["status"] != "pass":
                    break
        report["status"] = report["turns"][-1]["status"]
        if report["status"] == "pass" and report["gap"]:
            report["status"] = "unsupported"
    report["confirmations"] = sum(turn["confirmed"] for turn in report["turns"])
    report["follow_ups"] = len(report["turns"]) - 1
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--outcomes", action="store_true", help="Score autonomy and Undo across the Day suite"
    )
    parser.add_argument(
        "--baseline", action="store_true", help="Score the previous tools against the same outcomes"
    )
    parser.add_argument("--case", choices=(*CASES, *day_outcomes.EXTRA), action="append")
    parser.add_argument("--semantic", action="store_true", help="Run only the Day Task Type cases")
    parser.add_argument("--legacy-screen", action="store_true", help="Replay Day without block selection")
    parser.add_argument("--model", help="Opt in to paid OpenAI calls and configured routing")
    parser.add_argument(
        "--usd-per-million",
        type=float,
        nargs=2,
        metavar=("INPUT", "OUTPUT"),
        help="Estimate chat cost at flat input and output rates, excluding routing",
    )
    args = parser.parse_args()
    if args.model and not os.getenv("OPENAI_API_KEY"):
        parser.error("--model requires OPENAI_API_KEY")
    if args.usd_per_million and (not args.model or min(args.usd_per_million) < 0):
        parser.error("Rates require --model and must be nonnegative")
    if args.semantic and args.case:
        parser.error("Choose --semantic or --case")
    counts = Counter()
    totals, decisions = Counter(), Counter()
    suite = [*CASES, *day_outcomes.EXTRA] if args.outcomes or args.baseline else CASES
    for case in args.case or (SEMANTIC_CASES if args.semantic else suite):
        report = run(
            case, args.model, legacy_screen=args.legacy_screen, outcomes=args.outcomes, baseline=args.baseline
        )
        if (
            args.usd_per_million
            and len(report["usage"]) == sum(len(turn["calls"]) for turn in report["turns"]) > 0
        ):
            prompt, completion = args.usd_per_million
            report["cost_usd"] = (
                sum(
                    item["prompt_tokens"] * prompt + item["completion_tokens"] * completion
                    for item in report["usage"]
                )
                / 1_000_000
            )
        print(json.dumps(report), flush=True)
        counts[report["status"]] += 1
        for turn in report["turns"]:
            if "expected_decision" in turn:
                decisions[turn["expected_decision"]] += 1
            totals.update(
                turns=1,
                model_calls=len(turn["calls"]),
                confirmations=int(turn["confirmed"]),
                immediate_saves=int(
                    any(
                        k == "tracking_result" and v.get("status") == "recorded"
                        for k, v in turn.get("events", [])
                    )
                ),
                undo_checks=int("undo" in turn),
                unexpected_writes=int(bool(turn.get("unexpected_write"))),
            )
    summary = dict(mode="live" if args.model else "scripted", attempted=counts.total(), counts=counts)
    if args.outcomes or args.baseline or decisions:
        summary.update(expected_decisions=decisions, totals=totals)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
