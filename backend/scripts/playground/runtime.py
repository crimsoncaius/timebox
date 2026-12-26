"""Serial, standalone experiments. Never import this into the Timebox server."""

import asyncio
import json
import os
import re
import time
from contextlib import ExitStack, aclosing
from contextvars import ContextVar
from typing import Literal
from unittest.mock import patch
from uuid import UUID, uuid4

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from app.ai import decisions
from app.api.routes import assistant
from app.core.config import get_settings
from app.db.base import Base
from app.models.battle_plan import Task, TaskStatus
from app.services import assistant_agent as agent
from app.services import assistant_ambient as ambient
from scripts.assistant_baseline import CAPABILITIES
from scripts.presentation_eval import isolated_client
from scripts.presentation_fixtures import seed
from scripts.presentation_replay import FixtureModel

PAGES = [p for p in ambient.PAGES if p != "quick"]
CAPS = [*CAPABILITIES, "ambient_v1", "tracking_boundary_v1", "answer_reset_v1"]
TABLES = set(
    """activity_state days projects recurring_templates recurring_checklist_items
recurring_preplanning_slots recurrence_occurrences recurring_planned_block_realizations tasks
google_calendar_occurrences task_types time_blocks time_goals time_goal_targets""".split()
)


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class Experiment(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    screen: assistant.Screen
    history: list[Turn] = Field(default_factory=list, max_length=40)
    instructions: str = Field(default="", max_length=8000)
    routing: str = "auto"
    model: str = Field(default="", max_length=160)
    source: Literal["sample", "planner"] = "sample"
    demo: bool | Literal["navigation"] = False
    input_mode: Literal["text", "voice"] = "text"
    rates: tuple[float | None, float | None, float | None] = (None, None, None)
    router_usd: float | None = None


def copy_planner(url, target):
    """Read a consistent, limited snapshot. Never copy OAuth credentials or assistant history."""
    source = create_engine(url, hide_parameters=True)
    try:
        with source.connect() as db, target.begin() as out:
            if db.dialect.name == "postgresql":
                db.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            elif db.dialect.name == "sqlite":
                db.exec_driver_sql("PRAGMA query_only=ON")
                db.exec_driver_sql("BEGIN")
            else:
                raise ValueError("Expected PostgreSQL or SQLite.")
            scoped = "account_id" in {c["name"] for c in inspect(db).get_columns("projects")}
            if scoped:
                if not os.getenv("PLAYGROUND_ACCOUNT_ID"):
                    raise ValueError("Set PLAYGROUND_ACCOUNT_ID to select one planner.")
                account = str(UUID(os.environ["PLAYGROUND_ACCOUNT_ID"]))
                if db.dialect.name == "postgresql":
                    db.execute(text("SELECT set_config('timebox.account_id', :id, true)"), {"id": account})
            out.exec_driver_sql("PRAGMA defer_foreign_keys=ON")
            for name in sorted(TABLES):
                table = Base.metadata.tables[name]
                query = select(table)
                if scoped:
                    query = query.where(text("account_id = :account")).params(account=account)
                for rows in db.execute(query).mappings().partitions(500):
                    out.execute(table.insert(), [dict(row) for row in rows])
            if scoped and not out.scalar(text("SELECT count(*) FROM activity_state")):
                raise ValueError("No planner visible for this account.")
    finally:
        source.dispose()


def price(usage, rates):
    inp = usage.get("prompt_tokens", usage.get("input_tokens"))
    out = usage.get("completion_tokens", usage.get("output_tokens"))
    if inp is None or out is None:
        return {}
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or (
        usage.get("input_token_details") or {}
    ).get("cache_read", 0)
    counts = (inp - cached, cached, out)
    cost = None
    if all(not n or rate is not None for n, rate in zip(counts, rates, strict=True)):
        cost = sum(n * (rate or 0) for n, rate in zip(counts, rates, strict=True)) / 1e6
    return dict(input=inp, cached=cached, output=out, usd=cost)


class Recorder:
    def __init__(self, spec):
        self.spec = spec
        self.rows = []
        self.active = {}
        self.origin = time.perf_counter()
        self.attempt = ContextVar("attempt", default=None)
        self.messages = ContextVar("model_input")

    def now(self):
        return round((time.perf_counter() - self.origin) * 1000, 3)

    def start(self, kind, name, **details):
        row = dict(kind=kind, name=name, start=self.now(), details=details)
        self.rows.append(row)
        return row

    def end(self, row, status="ok", **details):
        row.update(end=self.now(), status=status)
        row["details"].update(details)

    def event(self, event):
        kind, name, data = event["event"], event["name"], event["data"]
        key = event["run_id"]
        if kind == "on_tool_start":
            self.active[key] = self.start("tool", name, arguments=data["input"])
        elif kind == "on_tool_end" and key in self.active:
            output = data["output"]
            value = getattr(output, "content", output)
            try:
                value = json.loads(value)
            except (ValueError, TypeError):
                pass
            failed = getattr(output, "status", "") == "error" or isinstance(value, dict) and "error" in value
            self.end(self.active.pop(key), "error" if failed else "ok", result=value)
        elif kind == "on_custom_event" and name in ("read_error", "answer_rejected"):
            self.end(self.active.pop(key, None) or self.start("guard", name), "error", result=data)

    def install(self, stack):
        spec = self.spec
        decision = ambient.decision
        router_row = ContextVar("router_row")
        fallback, events, route = agent.call_with_fallback, agent.agent_events, ambient.decide
        request, respond, call = decisions.send, assistant.response_events, agent.call_model

        async def model(target, messages):
            if spec.instructions:
                messages = [*messages[:1], SystemMessage(spec.instructions), *messages[1:]]
            self.messages.set([m.model_dump(mode="json", exclude_none=True) for m in messages])
            return await call(target, messages)

        async def attempts(candidates, once, **kwargs):
            async def record(candidate, progress):
                base = getattr(candidate, "bound", candidate)
                usage = getattr(base, "usage", None)
                before = len(usage or [])
                row = self.start(
                    "model",
                    agent.model_name(candidate) or "Scripted model",
                    page=self.attempt.get()["name"],
                    attempt_id=self.attempt.get()["details"]["attempt_id"],
                    messages=self.messages.get(),
                    tools=getattr(candidate, "kwargs", {}).get("tools", []),
                )
                clock = self.now

                class TimedStream:
                    async def astream(self, messages):
                        async with aclosing(candidate.astream(messages)) as stream:
                            async for chunk in stream:
                                if "ttft" not in row and (chunk.text or chunk.tool_call_chunks):
                                    row["ttft"] = round(clock() - row["start"], 3)
                                yield chunk

                try:
                    result = await once(TimedStream(), progress)
                    self.end(row, response=result.model_dump(mode="json", exclude_none=True))
                    stats = usage[-1] if usage and len(usage) > before else result.usage_metadata or {}
                    row["usage"] = (
                        price(stats, spec.rates)
                        if row["name"] == (spec.model or agent.chat_model_ids()[0])
                        else price(stats, (None,) * 3)
                    )
                    return result
                except asyncio.CancelledError:
                    self.end(row, "cancelled")
                    raise
                except Exception as exc:
                    self.end(row, "error", error=type(exc).__name__, code=getattr(exc, "status_code", None))
                    raise

            return await fallback(candidates, record, **kwargs)

        async def observe(*args, **kwargs):
            specialist = kwargs.get("specialist")
            page = specialist.page if specialist else "internal"
            start = self.start("agent", page, attempt_id=getattr(specialist, "id", None))
            self.attempt.set(start)
            try:
                async for item in events(*args, event_sink=self.event, **kwargs):
                    yield item
            except BaseException:
                self.end(start, "discarded" if specialist and specialist.revoked else "error")
                raise
            else:
                self.end(start)

        async def snap(payload, timeout):
            questions = payload["questions"]
            stage = "redirect" if "destination" in questions else next(iter(questions))
            title = {
                "stay": "1 · Stay or route?",
                "redirect": "2 · Destination, action and day",
            }.get(stage, payload["model"])
            row = self.start("router", title, request=payload, stage=stage)
            router_row.set(row)
            row["usd"] = spec.router_usd
            try:
                if spec.demo:
                    if spec.demo == "navigation":
                        await asyncio.sleep(0)  # Let all scripted calls start before any reply.
                    choices = (
                        {"stay": "route", "destination": "habits", "action": "navigate", "day": "none"}
                        if spec.demo == "navigation"
                        else {"stay": "stay"}
                    )
                    answer = {"answers": {
                        q: {"type": "choice", "choice": choices[q], "confidence": 1.0}
                        for q in questions if q in choices
                    }}
                    row["details"]["scripted"] = True
                else:
                    answer = await request(payload, timeout)
                self.end(row, response=answer)
                return answer
            except asyncio.CancelledError:
                self.end(row, "cancelled")
                raise
            except Exception as exc:
                self.end(row, "error", error=type(exc).__name__)
                raise

        async def step(stage, *args):
            result = await decision(stage, *args)
            row = router_row.get()
            row["details"]["accepted"] = result
            if next(iter(result.values())) is None:
                row["status"] = "fallback"
            return result

        async def decide(message, screen, references, local_logit=None):
            if spec.routing == "auto":
                result = await route(message, screen, references, local_logit)
                if get_settings().subq_api_key:
                    return result
                mode = "No SubQ key"
            else:
                result = ambient.Route(screen["page"] if spec.routing == "continue" else spec.routing)
                mode = "Forced"
            self.end(self.start("route", f"{mode} → {result.page}"))
            return result

        async def responses(*args, **kwargs):
            self.end(self.setup)
            history = [(HumanMessage if t.role == "user" else AIMessage)(t.content) for t in spec.history]
            args = list(args)
            args[2] = [*args[2], *history]
            kwargs["handoff_context"] = [*kwargs["handoff_context"], *history]
            async for kind, data in respond(*args, **kwargs):
                if kind in ("navigation", "owner", "handoff") or kind.endswith("_proposal"):
                    self.end(self.start("event", kind + " " + data.get("page", ""), result=data))
                yield kind, data

        for module, attr, fn in [
            (agent, "call_model", model),
            (agent, "call_with_fallback", attempts),
            (agent, "agent_events", observe),
            (assistant, "agent_events", observe),
            (decisions, "send", snap),
            (ambient, "decision", step),
            (ambient, "decide", decide),
            (assistant, "response_events", responses),
        ]:
            stack.enter_context(patch.object(module, attr, fn))


def run(spec):
    settings = get_settings()
    if spec.screen.page not in PAGES or spec.routing not in [
        *PAGES,
        "internal",
        "continue",
        "auto",
    ]:
        raise ValueError("Unsupported page or routing choice.")
    if spec.demo and (spec.source != "sample" or spec.screen.page != "day" or spec.routing != "auto"):
        raise ValueError("The scripted example uses Day, automatic routing and sample data.")
    if not spec.demo and not (
        settings.openai_api_key or settings.openrouter_api_key or settings.subq_api_key
    ):
        raise ValueError(
            "Set OPENAI_API_KEY or OPENROUTER_API_KEY in backend/.env and restart the playground."
        )
    url, key, zone = settings.database_url, settings.openrouter_api_key, settings.app_timezone
    with isolated_client(None) as (client, engine), ExitStack() as stack:
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        if spec.source == "planner":
            copy_planner(url, engine)
            stack.enter_context(patch.object(settings, "app_timezone", zone))
        else:
            seed(engine)
        screen = spec.screen.model_dump(mode="json", exclude_none=True)
        if spec.screen.page == "day" and "tasks" not in spec.screen.model_fields_set:
            with Session(engine) as db:
                screen["tasks"] = [
                    dict(id=str(t.id), label=t.title)
                    for t in db.scalars(select(Task).where(
                        Task.archived_at.is_(None), Task.deleted_at.is_(None), ~Task.is_blocked,
                        Task.status != TaskStatus.completed,
                        (Task.status == TaskStatus.in_progress)
                        | (Task.recurrence_kind.is_not(None) & Task.ready_to_plan),
                    ).order_by(Task.id).limit(200))
                ]
        if spec.demo:
            stack.enter_context(patch.object(settings, "subq_api_key", "scripted-only"))
            for attr in ("openai_api_key", "jev_api_key"):
                stack.enter_context(patch.object(settings, attr, None))
            models = [
                FixtureModel(
                    steps=[
                        dict(tool="read_activity", args=dict(lane="both", when=screen.get("date"))),
                        dict(
                            answer="The activity read is complete. Inspect the read_activity result for the day's blocks.",
                            cards="all",
                        ),
                    ]
                )
            ]
            stack.enter_context(patch.object(agent, "create_models", return_value=models))
        else:
            stack.enter_context(patch.object(settings, "openrouter_api_key", key))
            original = agent.create_models

            def live_models():
                candidates = [agent.create_chat_model(spec.model)] if spec.model else original()
                for candidate in candidates:
                    if hasattr(candidate, "usage"):
                        candidate.usage = []
                return candidates

            stack.enter_context(patch.object(agent, "create_models", live_models))
        chat = (
            client.post("/assistant/conversations", json=dict(surface="ambient", capabilities=CAPS))
            .raise_for_status()
            .json()
        )
        recorder = Recorder(spec)
        recorder.install(stack)
        recorder.origin = time.perf_counter()
        recorder.setup = recorder.start("setup", "Prepare context")
        response = client.post(
            f"/assistant/conversations/{chat['conversation_id']}/messages",
            json=dict(
                message=spec.message,
                run_id=str(uuid4()),
                capabilities=[*CAPS, "day_actions_v1"] if screen["page"] == "day" else CAPS,
                tracking_mode="review_later" if screen["page"] == "day" else "confirm",
                screen=screen,
                input_mode=spec.input_mode,
            ),
        )
        duration = recorder.now()
        response.raise_for_status()
        events = [(k, json.loads(v)) for k, v in re.findall(r"event: (\w+)\ndata: (.+)", response.text)]
        answer = ""
        for kind, data in events:
            if kind == "answer_reset":
                answer = ""
            elif kind == "text_delta":
                answer += data.get("text", "")
            elif kind == "tracking_result":
                answer = data.get("message") or data.get("name") or data["status"]
        for row in recorder.rows:
            if "end" not in row:
                recorder.end(row, "interrupted")
        discarded = {
            r["details"]["attempt_id"]
            for r in recorder.rows
            if r["kind"] == "agent" and r["status"] == "discarded"
        }
        for row in recorder.rows:
            if row["kind"] == "model" and row["details"]["attempt_id"] in discarded:
                row["discarded"] = True
        return dict(
            duration=duration,
            rows=recorder.rows,
            answer=answer,
            events=events,
            screen=screen,
            status=events[-1][0] if events else "interrupted",
        )
