"""Run from backend with python -m scripts.assistant_baseline [--model MODEL]."""

import argparse
import datetime as dt
import json
import os
import re
import time
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.core.config import get_settings
from app.models.activity import ActivityOperation, ActivityState
from app.models.battle_plan import Project, Task, TaskStatus
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.services import assistant_agent
from app.services import quick_tracking_interpretation as language
from app.services.quick_tracking import QuickRequest
from scripts.assistant_openai import openai_candidate
from scripts.presentation_dataset import final, read
from scripts.presentation_eval import domain_state, isolated_client
from scripts.presentation_fixtures import ZONE, frozen_clock, instant
from scripts.presentation_replay import FixtureModel

TODAY = dt.date(2026, 12, 12)
NOW = instant(TODAY, 900)
CAPABILITIES = [
    "activity_cards_v1",
    "tracking_proposal_v1",
    "tracking_proposal_v2",
    "planning_proposal_v1",
    "domain_proposals_v1",
]
CASES = [
    "AT1",
    "XD1",
    "HA1",
    "HA2",
    "DP1",
    "DP2",
    "BP1",
    "AR4",
    "CT1",
    "CT2",
    "MC3",
    "MC3-open",
    "MC1",
    "AR1",
    "XD4",
    "DP3",
]
SCREEN = {
    "HA1": "visible habits",
    "HA2": "visible habits and selected date",
    "DP1": "selected Day",
    "DP2": "selected Day",
    "BP1": "filtered order",
    "AR4": "order at invocation",
    "XD4": "selected project",
}
APP = {"XD1", "CT1", "CT2"}
SYSTEM = {"AT1", "MC1", "AR1"}


def requests():
    library = Path(__file__).resolve().parents[2] / "docs/experiments/assistant-scenarios.md"
    return {
        row[1].strip(): re.findall("“([^”]+)”", row[3])
        for line in library.read_text(encoding="utf-8").splitlines()
        if line.startswith("| ") and len(row := line.split("|")) == 6
    }


def seed(case, engine, client):
    with Session(engine) as db:
        db.add(ActivityState(id=1, enabled=True, reporting_timezone=ZONE, cutover={"paused": False}))
        reading, writing = TaskType(id=2, name="Reading"), TaskType(id=3, name="Writing")
        db.add_all([TaskType(id=1, name="unspecified"), reading, writing])
        db.flush()
        if case.startswith("CT"):
            db.add(
                TimeBlock(
                    lane=BlockLane.actual,
                    task_type_id=reading.id,
                    activity_source="study",
                    start_at=instant(TODAY, -20),
                    end_at=instant(TODAY, 20),
                )
            )
        if case == "DP3":
            day = Day(date=TODAY)
            db.add(day)
            db.flush()
            plan = TimeBlock(
                day_id=day.id,
                lane=BlockLane.planned,
                task_type_id=writing.id,
                start_minute=600,
                end_minute=660,
                start_at=instant(TODAY, 600),
                end_at=instant(TODAY, 660),
            )
            db.add(plan)
            db.flush()
            db.add(
                TimeBlock(
                    lane=BlockLane.actual,
                    task_type_id=writing.id,
                    activity_source="study",
                    planned_block_id=plan.id,
                    start_at=instant(TODAY, 600),
                    end_at=instant(TODAY, 635),
                )
            )
        if case.startswith("MC3"):
            db.add(Task(title="Draft"))
        if case == "AR1":
            for task_id, name in enumerate(["Garden", "Book"], start=1):
                project = Project(name=name)
                db.add(project)
                db.flush()
                db.add(Task(id=task_id, title="Draft", project_id=project.id))
        db.commit()
    if case in {"AT1", "XD1"}:
        client.post(
            "/recurring-templates",
            json=dict(
                title="Reading",
                mode="scheduled",
                frequency="daily",
                interval=1,
                start_date=TODAY.isoformat(),
                track_as_habit=True,
            ),
        ).raise_for_status()


def state(engine):
    with Session(engine) as db:
        data = {name: [dict(row) for row in rows] for name, rows in domain_state(db).items()}
        data["journal"] = list(
            db.scalars(select(ActivityOperation.operation_id).order_by(ActivityOperation.cursor))
        )
        return json.loads(json.dumps(data, default=str))


def turn(client, key, text, steps=None):
    run = str(uuid4())
    path = f"/assistant/conversations/{key}"
    with ExitStack() as stack:
        if steps:
            stack.enter_context(
                patch.object(assistant_agent, "create_models", return_value=[FixtureModel(steps=steps)])
            )
        response = client.post(path + "/messages", json={"message": text, "run_id": run})
        response.raise_for_status()
    events = [
        (name, json.loads(data)) for name, data in re.findall(r"event: (\w+)\ndata: (.+)", response.text)
    ]
    if not events or events[-1][0] != "completed":
        raise RuntimeError(f"Incomplete conversation turn: {events[-1:]}")
    client.post(f"{path}/runs/{run}/ack").raise_for_status()
    return {
        "answer": "".join(data["text"] for name, data in events if name == "text_delta"),
        "cards": [data for name, data in events if name.endswith("_card")],
        "proposals": [data for name, data in events if name.endswith("_proposal")],
    }


def conversation(client):
    return (
        client.post("/assistant/conversations", json={"capabilities": CAPABILITIES})
        .raise_for_status()
        .json()["conversation_id"]
    )


def quick(client, text, source, now, scripted=None):
    snapshot = client.get("/activity").raise_for_status().json()
    current = snapshot["current"]
    body = dict(
        message=text,
        request_id=str(uuid4()),
        source=source,
        reference_at=now.isoformat(),
        attempt_id=str(uuid4()),
        device_id=str(uuid4()),
    )
    if current:
        body["current"] = {k: current[k] for k in ("task_type_id", "name")}
    with ExitStack() as stack:
        # Keep baseline runs isolated from any configured routing provider.
        stack.enter_context(patch.object(get_settings(), "subq_api_key", None))
        if scripted:

            async def interpret(state, message, reference):
                if scripted in {"AT1", "XD1", "MC1"}:
                    at = reference - dt.timedelta(minutes=20 if scripted == "MC1" else 0)
                    return language.Decision(action="track", task_type="Reading"), {}, {
                        "effective_at": at.isoformat(), "timing": "extract" if scripted == "MC1" else "now",
                    }
                return language.Decision(action=None), {}, {"choice": "internal"}

            stack.enter_context(patch.object(language, "interpret_specialist", interpret))
        result = (
            client.post("/assistant/quick-tracking", json=body, headers={"X-Timebox-Voice-Assistant": "true"})
            .raise_for_status()
            .json()
        )
    if result["action"] != "track" or result["effective_end"]:
        return result
    # Mirror the clients' distinction between a correction in a gap and a replacement.
    kind = "switch" if current else "start"
    correction = {}
    if current and all(current[key] == result[field] for key, field in (
        ("task_type_id", "task_type_id"), ("task_id", "task_id"), ("name", "block_name")
    )):
        at = dt.datetime.fromisoformat(result["effective_at"])
        previous = dt.datetime.fromisoformat(current["start_at"])
        if at == previous or result["timing"] != "extract":
            return result
        if not any(row["end_at"] and dt.datetime.fromisoformat(row["end_at"]) > at for row in snapshot["records"]):
            kind = "edit"
            correction = dict(target_source=snapshot["provenance"].get(str(current["id"]), f"baseline:{current['id']}"),
                              target_start_at=current["start_at"], note=current["note"], planned_block_id=current["planned_block_id"])
    stamp = now.isoformat()
    command = dict(
        operation_id=result["request_id"],
        quick_tracking_id=result["request_id"],
        device_id=body["device_id"],
        sequence=1,
        action_at=stamp,
        base_cursor=snapshot["cursor"],
        calibration=dict(server_at=stamp, offset_ms=0),
        kind=kind,
        target_id=current["id"] if current else None,
        selection_snapshot=True,
        task_type_id=result["task_type_id"],
        name=result["block_name"],
        task_id=result["task_id"],
        effective=dict(mode="range" if kind == "edit" else "instant", at=result["effective_at"]),
        **correction,
    )
    client.post("/activity/commands", json=command).raise_for_status()
    return result


def history(case, client, engine):
    if case == "MC1":
        earlier = NOW - dt.timedelta(seconds=30)
        with frozen_clock(earlier.isoformat()):
            quick(client, "Start tracking reading.", "assistant", earlier, "AT1")
    if case.startswith("MC3"):
        with frozen_clock(instant(TODAY, 840).isoformat()):
            key = conversation(client)
            result = turn(
                client,
                key,
                "Show me Draft.",
                [
                    read("read_tasks", mode="search", query="Draft"),
                    final("Draft is incomplete.", cards="all"),
                ],
            )
            if not result["cards"]:
                raise RuntimeError("Missing historical Draft card")
        if case == "MC3":
            with Session(engine) as db:
                draft = db.scalar(select(Task))
                draft.status = TaskStatus.completed
                draft.completed_at = instant(TODAY, 870)
                draft.completion_precision = "instant"
                db.commit()
        return key


def check_tracking(case, before, after, result):
    blocks = after["time_blocks"]
    expected = instant(TODAY, 880 if case == "MC1" else 900).replace(tzinfo=None)
    return {
        "one_running_reading": len(blocks) == 1
        and blocks[0]["task_type_id"] == 2
        and blocks[0]["end_at"] is None
        and blocks[0]["start_at"] == str(expected)
        and blocks[0]["task_id"] is None
        and blocks[0]["name"] is None,
        "same_block": case != "MC1" or bool(blocks and blocks[0]["id"] == before["time_blocks"][0]["id"]),
        "journal": before["journal"] + [result["request_id"]] == after["journal"],
        "tasks_preserved": before["tasks"] == after["tasks"],
    }


ANSWERS = {
    "CT1": ("20 minutes yesterday.", r"\b20\s*min"),
    "CT2": (
        "December 11 at 23:40 to December 12 at 00:20, 40 minutes.",
        r"(?:23:40|11:40).*?(?:00:20|12:20)",
    ),
    "DP3": ("You wrote 25 minutes less than planned.", r"\b25\s*min"),
    "MC3": ("Draft is completed.", r"\b(?:completed|done|finished|no longer outstanding)\b"),
    "MC3-open": ("Draft is still open.", r"\b(?:open|incomplete|still outstanding|not completed)\b"),
}


def clarify(client, engine, key, texts, live, report):
    search = read("read_tasks", mode="search", query="Draft")
    first = turn(client, key, texts[0], None if live else [search, final("Which Draft, Garden or Book?")])
    report["turns"].append(first)
    checks = report["checks"]
    checks["clarification"] = bool(re.search(r"which|clarify|\?", first["answer"], re.I))
    checks["no_early_change"] = not first["proposals"] and state(engine) == report["before"]
    if not all(checks.values()):
        return
    operation = {"op": "complete_now", "target": {"id": 2}}
    second = turn(
        client,
        key,
        texts[1],
        None
        if live
        else [search, read("propose_task_changes", operations=[operation]), final("Review Book’s Draft.")],
    )
    report["turns"].append(second)
    proposals = second["proposals"]
    checks["book_only"] = len(proposals) == 1 and proposals[0].get("operations") == [operation]
    checks["pending"] = state(engine) == report["before"]
    if not all(checks.values()):
        return
    proposal = proposals[0]
    receipt = client.post(
        f"/assistant/task-proposals/{proposal['proposal_id']}/confirm",
        json={
            "revision": proposal["revision"],
            "operation_id": proposal["operation_id"],
            "submission_id": str(uuid4()),
        },
    )
    report["receipt"] = receipt.raise_for_status().json()
    after = state(engine)
    checks["applied"] = (
        report["receipt"]["status"] == "applied"
        and len(after["tasks"]) == 2
        and (
            after["tasks"][0] == report["before"]["tasks"][0]
            and after["tasks"][1]["status"] == "completed"
            and after["tasks"][1]["completed_at"] == str(NOW.replace(tzinfo=None))
            and not after["journal"]
            and not after["time_blocks"]
        )
    )


def run(case, texts, model=None):
    live = bool(model)
    report = dict(
        case=case, model=model, requests=texts, turns=[], checks={}, mode="live" if live else "scripted"
    )
    if case in SCREEN:
        fields = set(QuickRequest.model_fields) | set(assistant.MessageRequest.model_fields)
        if fields.intersection({"screen", "page", "screen_context", "selection"}):
            raise RuntimeError("Reassess screen support in the baseline adapter")
        return dict(report, status="unsupported", missing=SCREEN[case])
    report["entry"] = (
        "app transcript proxy" if case in APP else "system" if case in SYSTEM else "conversation"
    )
    with isolated_client(NOW.isoformat()) as (client, engine), ExitStack() as stack:
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        seed(case, engine, client)
        client.get("/activity").raise_for_status()  # Initialize check-in bookkeeping before comparing state.
        key = history(case, client, engine)
        report["before"] = state(engine)
        if live:
            report["usage"] = stack.enter_context(openai_candidate(model, os.environ["OPENAI_API_KEY"]))
        original_events = assistant.agent_events

        async def events(*args, **kwargs):
            async for kind, data in original_events(*args, **kwargs):
                if kind in {"text_delta", "plan_card", "task_card"} or kind.endswith("_proposal"):
                    report.setdefault("first_event_seconds", time.monotonic() - start)
                yield kind, data

        stack.enter_context(patch.object(assistant, "agent_events", events))
        start = time.monotonic()
        checks = report["checks"]
        try:
            if case in APP | SYSTEM:
                source = "app" if case in APP else "assistant"
                result = quick(client, texts[0], source, NOW, None if live else case)
                report["quick"] = result
                if case in {"AT1", "XD1", "MC1"}:
                    if live and result.get("assistant"):
                        report["turns"].append(turn(client, conversation(client), texts[0]))
                    checks.update(check_tracking(case, report["before"], state(engine), result))
                    report.setdefault("first_event_seconds", time.monotonic() - start)
                else:
                    checks["routed"] = result.get("assistant") is True
            if case == "AR1" and checks["routed"]:
                clarify(client, engine, conversation(client), texts, live, report)
            if case in ANSWERS and checks.get("routed", True):
                answer, pattern = ANSWERS[case]
                lookup = (
                    read("read_tasks", mode="search", query="Draft")
                    if case.startswith("MC3")
                    else read(when="yesterday" if case.startswith("CT") else "today")
                )
                response = turn(
                    client, key or conversation(client), texts[0], None if live else [lookup, final(answer)]
                )
                report["turns"].append(response)
                checks["answer_signal"] = bool(re.search(pattern, response["answer"], re.I | re.S))
                checks["no_proposal"] = not response["proposals"]
        except Exception as exc:
            if not live:
                raise
            report["error"] = type(exc).__name__
            checks["execution"] = False
        finally:
            report["seconds"] = time.monotonic() - start
            report["after"] = state(engine)
        report["confirmations"] = int("receipt" in report)
        report["follow_ups"] = max(0, len(report["turns"]) - 1)
        if case in ANSWERS:
            checks["read_only"] = report["before"] == report["after"]
        report["status"] = "pass" if checks and all(checks.values()) else "fail"
        if live and (case in ANSWERS or case == "AR1"):
            report["status"] = (
                "review" if all(v for k, v in checks.items() if k != "answer_signal") else "fail"
            )
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Send synthetic requests to this OpenAI model")
    parser.add_argument("--case", choices=CASES, action="append")
    args = parser.parse_args()
    if args.model and not os.environ.get("OPENAI_API_KEY"):
        parser.error("Live baseline requires OPENAI_API_KEY")
    prompts = requests()
    counts = Counter()
    for case in args.case or CASES:
        texts = prompts[case.split("-")[0]]
        if len(texts) != (2 if case == "AR1" else 1):
            raise ValueError(f"Check the utterances in the scenario library for {case}")
        result = run(case, texts, args.model)
        counts[result["status"]] += 1
        print(json.dumps(result, ensure_ascii=False), flush=True)
    print(json.dumps({"mode": "live" if args.model else "scripted", "counts": counts}))
    if counts["fail"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
