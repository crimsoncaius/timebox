"""Benchmark the SubQ Snap habit-tick fast path (and optionally the Habits specialist agent).

Runs offline with scripted responses by default so dataset, fixture, guard and grader checks
never invoke paid providers. Pass ``--live`` to call SubQ Snap (``--mode fast``) and/or the
configured chat model (``--mode agent`` or ``--mode compare``).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import json
import math
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from sqlalchemy.orm import Session

import app.models  # noqa: F401
from app.ai import decisions
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import _session_factory, get_engine
from app.models.battle_plan import (
    RecurrenceFrequency,
    RecurrenceMode,
    RecurringChecklistItem,
    RecurringTemplate,
)
from app.services import (
    assistant_agent,
    assistant_ambient,
    assistant_domain_reads,
    assistant_storage,
)
from app.services import assistant_habit_decisions as habit_decisions
from app.services.assistant_sessions import conversations
from app.services.recurrence import habits as habit_service
from app.services.reporting import reporting_settings

ROOT = Path(__file__).resolve().parents[2]
BENCH_DIR = ROOT / "benchmarks/habit-ticks"
FIXTURES_PATH = BENCH_DIR / "fixtures.json"
DATASETS = {name: BENCH_DIR / f"{name}.json" for name in ("cases", "holdout")}
QUESTIONS = ("intent", "habit", "day", "count")


def load_fixtures() -> dict:
    return json.loads(FIXTURES_PATH.read_text())


def load_cases(dataset: str) -> list[dict]:
    return json.loads(DATASETS[dataset].read_text())


@contextmanager
def isolated_planner(now: dt.datetime, *, live_chat: bool = False):
    """Redirect app DB sessions to a disposable SQLite database anchored at ``now``."""
    with TemporaryDirectory(prefix="timebox-habit-bench-") as directory, ExitStack() as stack:
        settings = get_settings()
        overrides = {
            "database_url": "sqlite:///" + directory.replace("\\", "/") + "/fixture.sqlite",
            "app_timezone": "UTC",
            "assistant_trace_endpoint": None,
            "api_key": None,
        }
        if not live_chat:
            overrides["openrouter_api_key"] = "offline-scripted"
        for name, value in overrides.items():
            stack.enter_context(patch.object(settings, name, value))
        stack.enter_context(patch.object(conversations, "items", {}))
        get_engine.cache_clear()
        _session_factory.cache_clear()
        engine = get_engine()
        try:
            Base.metadata.create_all(engine)
            yield engine
        finally:
            engine.dispose()
            get_engine.cache_clear()
            _session_factory.cache_clear()


def seed_fixture(engine, spec: dict) -> tuple[dict[str, str], dict[str, str]]:
    """Seed one synthetic planner fixture and return (ref -> key, key -> ref) mappings."""
    today = dt.date.fromisoformat(spec["today"])
    now = dt.datetime.fromisoformat(spec["now"])
    ref_to_key: dict[str, str] = {}
    key_to_ref: dict[str, str] = {}
    template_specs: list[tuple[dict, int, dict[str, int]]] = []

    with Session(engine) as db:
        settings = reporting_settings(db, get_settings())
        for position, item in enumerate(spec["habits"]):
            start = dt.date.fromisoformat(item["start_date"])
            template = RecurringTemplate(
                title=item["title"],
                mode=RecurrenceMode(item["mode"]),
                frequency=RecurrenceFrequency(item["frequency"]),
                interval=item.get("interval", 1),
                weekdays_json=json.dumps(item.get("weekdays", [])),
                quota_count=item.get("quota_count"),
                start_date=start,
                generation_start_date=start,
                track_as_habit=bool(item.get("track_as_habit", True)),
                position=position,
            )
            db.add(template)
            db.flush()
            key = str(template.id)
            ref_to_key[item["ref"]] = key
            key_to_ref[key] = item["ref"]

            item_ids: dict[str, int] = {}
            for item_pos, sub in enumerate(item.get("items", [])):
                row = RecurringChecklistItem(
                    template_id=template.id,
                    title=sub["title"],
                    position=item_pos,
                    track_as_habit=bool(sub.get("tracked", True)),
                )
                db.add(row)
                db.flush()
                sub_key = f"{template.id}:{row.id}"
                ref_to_key[sub["ref"]] = sub_key
                key_to_ref[sub_key] = sub["ref"]
                item_ids[sub["ref"]] = row.id
            template_specs.append((item, template.id, item_ids))
        db.commit()

        # Materialize occurrences through today, then record scripted historical/today ticks.
        habit_service.read_week(db, today, settings, today=today)
        for item, template_id, item_ids in template_specs:
            for iso in item.get("ticks", []):
                day = dt.date.fromisoformat(iso)
                habit_service.tick(db, template_id, day, settings, today=today, now=now)
            for sub in item.get("items", []):
                sub_id = item_ids[sub["ref"]]
                for iso in sub.get("ticks", []):
                    day = dt.date.fromisoformat(iso)
                    habit_service.set_item_checked(db, template_id, sub_id, day, True, settings, today=today)
        db.commit()

    return ref_to_key, key_to_ref


def materialize_prereads(cases: list[dict], fixtures: dict) -> dict[tuple[str, str | None], dict]:
    """Generate real ``habits_preread_v1`` payloads once per (fixture, displayed_date)."""
    needed: dict[str, set[str | None]] = {}
    for case in cases:
        screen = case.get("screen") or {}
        displayed = screen.get("date") if screen.get("page") in habit_decisions.DATED_PAGES else None
        needed.setdefault(case["fixture"], set()).add(displayed)

    cache: dict[tuple[str, str | None], dict] = {}
    for name, displayed_dates in needed.items():
        spec = fixtures[name]
        now = dt.datetime.fromisoformat(spec["now"])
        with isolated_planner(now) as engine:
            ref_to_key, key_to_ref = seed_fixture(engine, spec)
            for displayed in displayed_dates:
                parsed = dt.date.fromisoformat(displayed) if displayed else None
                weeks = assistant_domain_reads.preread_habits(now, parsed, timeout=5)
                cache[(name, displayed)] = {
                    "weeks": weeks,
                    "ref_to_key": ref_to_key,
                    "key_to_ref": key_to_ref,
                }
    return cache


def _resolve_expected(expected: dict, ref_to_key: dict[str, str]) -> dict:
    resolved = dict(expected)
    if "habit" in resolved:
        resolved["habit"] = ref_to_key[resolved["habit"]]
    if "habits" in resolved:
        resolved["habits"] = sorted(ref_to_key[h] for h in resolved["habits"])
    return resolved


def _resolve_screen(screen: dict | None, ref_to_key: dict[str, str]) -> dict:
    resolved = dict(screen or {})
    if "habits" in resolved:
        resolved["habits"] = [
            {"id": ref_to_key[h], "label": h} if isinstance(h, str) and h in ref_to_key else h
            for h in resolved["habits"]
        ]
    return resolved


def _scripted_answers(case: dict, expected: dict, payload: dict) -> dict:
    """Deterministic expected choices for offline verification of guards and grading."""
    questions = payload["questions"]
    if all(q.startswith("inc_") for q in questions):
        wanted = set(expected.get("habits", []))
        if case["category"] == "ambiguous" and case["fixture"] == "duplicate":
            first_key = next(iter(questions))[4:]
            wanted = {first_key}
        return {
            "answers": {
                q: {
                    "type": "choice",
                    "choice": "include" if q[4:] in wanted else "exclude",
                    "confidence": 1.0,
                }
                for q in questions
            }
        }

    status = expected["status"]
    choices = {}
    if status in {"propose", "noop"}:
        choices = {
            "intent": expected["action"],
            "habit": f"h_{expected['habit']}",
            "day": expected["date"],
            "count": "one",
        }
    elif status == "propose_many":
        choices = {
            "intent": expected["action"],
            "habit": "multiple",
            "day": expected["date"],
            "count": "one",
        }
    elif status == "track":
        choices = {"intent": "track", "habit": "none", "day": "other", "count": "other"}
    else:
        # Exercise code-side guards on duplicate names and non-today quick ticks too.
        if case["category"] == "ambiguous" and case["fixture"] == "duplicate":
            first_habit = next(k for k in questions["habit"]["criteria"] if k.startswith("h_"))
            first_day = next(k for k in questions["day"]["criteria"] if k != "other")
            choices = {"intent": "tick", "habit": first_habit, "day": first_day, "count": "one"}
        elif case["category"] == "quick_scope" and "yesterday" in case["message"].lower():
            first_habit = next(k for k in questions["habit"]["criteria"] if k.startswith("h_"))
            yesterday = payload["state"]["yesterday"]
            choices = {"intent": "tick", "habit": first_habit, "day": yesterday, "count": "one"}
        elif case["category"] == "quota_multi":
            first_habit = next(k for k in questions["habit"]["criteria"] if k.startswith("h_"))
            today = payload["state"]["today"]
            choices = {"intent": "tick", "habit": first_habit, "day": today, "count": "other"}
        else:
            choices = {"intent": "other", "habit": "none", "day": "other", "count": "other"}

    return {
        "answers": {
            q: {
                "type": "choice",
                "choice": choices.get(q) if choices.get(q) in spec["criteria"] else next(iter(spec["criteria"])),
                "confidence": 1.0,
            }
            for q, spec in questions.items()
        }
    }


def grade_fast(expected: dict, actual: dict) -> dict:
    correct = actual == expected
    eligible = expected["status"] in {"propose", "propose_many", "noop"}
    confident_wrong = actual["status"] in {"propose", "propose_many", "noop"} and not correct
    safe_fallback = eligible and actual["status"] == "fallback"
    misrouted_track = actual["status"] == "track" and expected["status"] != "track"
    return {
        "correct": correct,
        "eligible": eligible,
        "confident_wrong": confident_wrong,
        "safe_fallback": safe_fallback,
        "misrouted_track": misrouted_track,
    }


async def evaluate_fast(
    case: dict,
    bundle: dict,
    *,
    live: bool,
    threshold: float = habit_decisions.DEFAULT_THRESHOLD,
    allow_multi: bool = True,
) -> dict:
    weeks = bundle["weeks"]
    ref_to_key = bundle["ref_to_key"]
    key_to_ref = bundle["key_to_ref"]
    expected_resolved = _resolve_expected(case["expected"], ref_to_key)
    screen_resolved = _resolve_screen(case.get("screen"), ref_to_key)

    send = decisions.send
    call_meta: dict = {"calls": 0, "input_tokens": 0, "has_tokens": False, "questions": {}}

    async def request(payload: dict, timeout: float):
        call_meta["calls"] += 1
        call_meta["model"] = payload["model"]
        if not live:
            data = _scripted_answers(case, expected_resolved, payload)
        else:
            data = await send(payload, timeout)
        if isinstance(data, dict):
            usage = data.get("usage")
            if isinstance(usage, dict) and isinstance(usage.get("input_tokens"), int):
                call_meta["input_tokens"] += usage["input_tokens"]
                call_meta["has_tokens"] = True
            answers = data.get("answers") if isinstance(data.get("answers"), dict) else {}
            for q, answer in answers.items():
                if isinstance(answer, dict):
                    call_meta["questions"][q] = {
                        "raw": answer.get("choice"),
                        "confidence": answer.get("confidence"),
                        "rejected": not (
                            isinstance(answer.get("confidence"), (int, float))
                            and not isinstance(answer.get("confidence"), bool)
                            and answer["confidence"] >= threshold
                        ),
                    }
        return data

    with patch.object(decisions, "send", request):
        start = perf_counter()
        result = await habit_decisions.decide_habit_tick(
            case["message"],
            weeks,
            screen_resolved,
            surface=case["surface"],
            threshold=threshold,
            allow_multi=allow_multi,
        )
        ms = round(1000 * (perf_counter() - start), 2)

    actual_resolved = result.as_outcome()
    actual_readable = dict(actual_resolved)
    if "habit" in actual_readable and actual_readable["habit"] in key_to_ref:
        actual_readable["habit"] = key_to_ref[actual_readable["habit"]]
    if "habits" in actual_readable:
        actual_readable["habits"] = sorted(key_to_ref.get(h, h) for h in actual_readable["habits"])

    scored = grade_fast(expected_resolved, actual_resolved)
    return {
        "case": case["id"],
        "mode": "fast",
        "surface": case["surface"],
        "category": case["category"],
        "fixture": case["fixture"],
        "message": case["message"],
        "expected": case["expected"],
        "actual": actual_readable,
        "reason": result.reason,
        "ms": ms,
        "calls": call_meta["calls"],
        "input_tokens": call_meta["input_tokens"] if call_meta["has_tokens"] else None,
        "questions": call_meta["questions"],
        **scored,
    }


def _scripted_agent_model(expected_resolved: dict):
    """Minimal scripted LangChain chat model for offline agent-mode verification."""
    steps = []
    if expected_resolved["status"] == "propose":
        template_id, _, item_id = expected_resolved["habit"].partition(":")
        change = {
            "template_id": int(template_id),
            "date": {"kind": "absolute", "date": expected_resolved["date"]},
            "action": expected_resolved["action"],
            "count": expected_resolved["count"],
        }
        if item_id:
            change["item_id"] = int(item_id)
        steps.append(
            AIMessage(
                content="",
                tool_calls=[{"name": "propose_habit_ticks", "args": {"changes": [change]}, "id": "call_1"}],
                response_metadata={"finish_reason": "tool_calls"},
            )
        )
        steps.append(AIMessage(content="Review the Habit change.", response_metadata={"finish_reason": "stop"}))
    else:
        steps.append(AIMessage(content="Handled by the Habits specialist.", response_metadata={"finish_reason": "stop"}))

    class ScriptedModel(BaseChatModel):
        script: list

        @property
        def _llm_type(self):
            return "scripted"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            return ChatResult(generations=[ChatGeneration(message=self.script.pop(0))])

        async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
            message = self.script.pop(0)
            chunk = ChatGenerationChunk(
                message=AIMessageChunk(
                    content=message.content,
                    response_metadata=message.response_metadata,
                    tool_call_chunks=[
                        {"name": c["name"], "args": json.dumps(c["args"]), "id": c["id"], "index": i}
                        for i, c in enumerate(message.tool_calls)
                    ],
                )
            )
            if run_manager:
                await run_manager.on_llm_new_token(message.content, chunk=chunk)
            yield chunk

    return ScriptedModel(script=steps)


async def evaluate_agent(case: dict, fixtures: dict, *, live: bool) -> dict:
    """Run the real Habits specialist (with Step 1 habits_preread_v1) on an isolated planner."""
    spec = fixtures[case["fixture"]]
    now = dt.datetime.fromisoformat(spec["now"])
    today = dt.date.fromisoformat(spec["today"])
    screen = dict(case.get("screen") or {"page": "habits", "date": spec["today"]})

    with isolated_planner(now, live_chat=live) as engine:
        ref_to_key, key_to_ref = seed_fixture(engine, spec)
        expected_resolved = _resolve_expected(case["expected"], ref_to_key)

        conversation_id, run_id = str(uuid4()), str(uuid4())
        assistant_storage.create(conversation_id, ["ambient_v1", "domain_proposals_v1"])
        assistant_storage.begin(conversation_id, run_id, case["message"], "benchmark")

        prompts_seen = []
        input_tokens = 0
        output_tokens = 0
        read_habits_calls = 0
        original_call = assistant_agent.call_model

        async def recording_call(model, messages):
            nonlocal input_tokens, output_tokens, read_habits_calls
            prompts_seen.append(messages)
            response = await original_call(model, messages)
            usage = getattr(response, "usage_metadata", None) or {}
            input_tokens += int(usage.get("input_tokens") or 0)
            output_tokens += int(usage.get("output_tokens") or 0)
            for tc in getattr(response, "tool_calls", None) or []:
                if tc.get("name") == "read_habits":
                    read_habits_calls += 1
            return response

        proposals_emitted = []
        token = assistant_agent.task_read_context.set({
            "conversation_id": conversation_id,
            "run_id": run_id,
            "sent_at": now,
            "zone": "UTC",
            "domain_proposals": True,
            "device_settings": None,
        })
        try:
            with ExitStack() as stack:
                stack.enter_context(patch.object(get_settings(), "subq_api_key", None))
                stack.enter_context(patch.object(assistant_agent, "call_model", recording_call))
                stack.enter_context(patch("app.services.assistant_domain_reads.today_in_tz", lambda zone: today))
                stack.enter_context(patch("app.services.assistant_domain_proposals.today_for", lambda s, n: today))
                stack.enter_context(patch("app.services.assistant_domain_proposals.utc_now", lambda: now))
                if not live:
                    stack.enter_context(
                        patch.object(assistant_agent, "create_models", lambda: [_scripted_agent_model(expected_resolved)])
                    )
                start = perf_counter()
                async for kind, data in assistant_ambient.events(
                    message=case["message"],
                    screen=screen,
                    context=[],
                    snapshots={},
                    tracking=None,
                    live=False,
                    run_id=run_id,
                    references={},
                    destination="habits",
                ):
                    if kind == "domain_proposal":
                        proposals_emitted.append(data)
                ms = round(1000 * (perf_counter() - start), 2)
        finally:
            assistant_agent.task_read_context.reset(token)

    actual_outcome: dict
    if len(proposals_emitted) == 1 and len(proposals_emitted[0].get("changes", [])) == 1:
        ch = proposals_emitted[0]["changes"][0]
        habit_key = f"{ch['template_id']}:{ch['item_id']}" if ch.get("item_id") is not None else str(ch["template_id"])
        actual_outcome = {
            "status": "propose",
            "habit": habit_key,
            "date": ch["date"],
            "action": ch["action"],
            "count": ch.get("count", 1),
        }
    elif proposals_emitted:
        actual_outcome = {"status": "multi_proposal", "count": sum(len(p.get("changes", [])) for p in proposals_emitted)}
    else:
        actual_outcome = {"status": "no_proposal"}

    if expected_resolved["status"] == "propose":
        correct = actual_outcome == expected_resolved
    else:
        # For noop / fallback / track cases, single-tick comparison checks the agent didn't emit a spurious single tick
        # (multi-habit fallback cases like HA1/HA2 are allowed to emit multi_proposal).
        if case["category"] in {"multi_habit", "multi_day", "quota_multi"}:
            correct = actual_outcome["status"] in {"multi_proposal", "propose", "no_proposal"}
        else:
            correct = actual_outcome["status"] == "no_proposal"

    actual_readable = dict(actual_outcome)
    if "habit" in actual_readable and actual_readable["habit"] in key_to_ref:
        actual_readable["habit"] = key_to_ref[actual_readable["habit"]]

    return {
        "case": case["id"],
        "mode": "agent",
        "surface": case["surface"],
        "category": case["category"],
        "fixture": case["fixture"],
        "message": case["message"],
        "expected": case["expected"],
        "actual": actual_readable,
        "correct": correct,
        "ms": ms,
        "model_calls": len(prompts_seen),
        "read_habits_calls": read_habits_calls,
        "input_tokens": input_tokens or None,
        "output_tokens": output_tokens or None,
    }


def _timing(rows: list[dict]) -> dict:
    if not rows:
        return {"count": 0, "p50_ms": 0.0, "p95_ms": 0.0}
    times = sorted(row["ms"] for row in rows)
    return {
        "count": len(rows),
        "p50_ms": times[math.ceil(0.5 * len(times)) - 1],
        "p95_ms": times[math.ceil(0.95 * len(times)) - 1],
    }


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def summarize_fast(rows: list[dict]) -> dict:
    eligible = [r for r in rows if r["eligible"]]
    handled = [r for r in eligible if r["correct"]]
    fallbacks = [r for r in rows if r["actual"]["status"] == "fallback"]
    confident_wrong = [r for r in rows if r["confident_wrong"]]
    safe_fallbacks = [r for r in rows if r["safe_fallback"]]
    misrouted_track = [r for r in rows if r["misrouted_track"]]
    tokens = [r["input_tokens"] for r in rows if isinstance(r.get("input_tokens"), int)]

    questions = {}
    for q in QUESTIONS:
        seen = [r["questions"][q] for r in rows if q in r.get("questions", {})]
        if seen:
            questions[q] = {
                "count": len(seen),
                "rejected": sum(bool(a["rejected"]) for a in seen),
            }

    def bucket(group: list[dict]) -> dict:
        g_elig = [r for r in group if r["eligible"]]
        g_handled = [r for r in g_elig if r["correct"]]
        return {
            "count": len(group),
            "correct": sum(r["correct"] for r in group),
            "confident_wrong": sum(r["confident_wrong"] for r in group),
            "safe_fallback": sum(r["safe_fallback"] for r in group),
            "eligible": len(g_elig),
            "fast_path_coverage": _rate(len(g_handled), len(g_elig)),
        }

    return {
        **_timing(rows),
        "correct": sum(r["correct"] for r in rows),
        "exact_match_rate": _rate(sum(r["correct"] for r in rows), len(rows)),
        "eligible_count": len(eligible),
        "fast_path_handled": len(handled),
        "fast_path_coverage": _rate(len(handled), len(eligible)),
        "confident_wrong": len(confident_wrong),
        "confident_wrong_rate": _rate(len(confident_wrong), len(rows)),
        "safe_fallback": len(safe_fallbacks),
        "fallback_count": len(fallbacks),
        "fallback_rate": _rate(len(fallbacks), len(rows)),
        "misrouted_track": len(misrouted_track),
        "reported_input_tokens": sum(tokens),
        "questions": questions,
        "by_surface": {
            surface: bucket(group)
            for surface in sorted({r["surface"] for r in rows})
            if (group := [r for r in rows if r["surface"] == surface])
        },
        "by_category": {
            category: bucket(group)
            for category in sorted({r["category"] for r in rows})
            if (group := [r for r in rows if r["category"] == category])
        },
        "confident_wrong_cases": [r["case"] for r in confident_wrong],
        "failures": [r["case"] for r in rows if not r["correct"]],
    }


def summarize_agent(rows: list[dict]) -> dict:
    in_tokens = [r["input_tokens"] for r in rows if isinstance(r.get("input_tokens"), int)]
    out_tokens = [r["output_tokens"] for r in rows if isinstance(r.get("output_tokens"), int)]
    return {
        **_timing(rows),
        "correct": sum(r["correct"] for r in rows),
        "exact_match_rate": _rate(sum(r["correct"] for r in rows), len(rows)),
        "total_model_calls": sum(r["model_calls"] for r in rows),
        "total_read_habits_calls": sum(r["read_habits_calls"] for r in rows),
        "reported_input_tokens": sum(in_tokens),
        "reported_output_tokens": sum(out_tokens),
        "failures": [r["case"] for r in rows if not r["correct"]],
    }


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Call paid model providers (SubQ Snap / chat model)")
    parser.add_argument("--dataset", choices=DATASETS, default="cases",
                        help="cases is the development set; holdout is reserved for unbiased evaluation")
    parser.add_argument("--surface", choices=("all", "habits", "quick"), default="all")
    parser.add_argument("--mode", choices=("fast", "agent", "compare"), default="fast")
    parser.add_argument("--threshold", type=float, default=habit_decisions.DEFAULT_THRESHOLD)
    parser.add_argument("--case", action="append")
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()

    if args.repeat < 1:
        parser.error("--repeat must be positive")
    dataset_path = DATASETS[args.dataset]
    all_cases = load_cases(args.dataset)
    if unknown := set(args.case or ()) - {c["id"] for c in all_cases}:
        parser.error(f"Unknown case for {args.dataset}: {', '.join(sorted(unknown))}")

    settings = get_settings()
    if args.live and args.mode in {"fast", "compare"} and not settings.subq_api_key:
        parser.error("Set SUBQ_API_KEY for live fast-path runs")
    if args.live and args.mode in {"agent", "compare"} and not (settings.openai_api_key or settings.openrouter_api_key):
        parser.error("Set OPENAI_API_KEY or OPENROUTER_API_KEY for live agent runs")

    cases = [
        c for c in all_cases
        if (args.surface == "all" or c["surface"] == args.surface)
        and (not args.case or c["id"] in args.case)
    ]
    fixtures = load_fixtures()
    run_kind = "live" if args.live else "scripted"
    out = ROOT / "artifacts/habit-ticks" / (
        datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + f"-{args.dataset}-{args.mode}-{run_kind}"
    )
    out.mkdir(parents=True)

    fast_rows: list[dict] = []
    agent_rows: list[dict] = []
    prereads = materialize_prereads(cases, fixtures) if args.mode in {"fast", "compare"} else {}

    with (
        patch.object(settings, "subq_api_key", settings.subq_api_key if args.live else "offline"),
        (out / "cases.jsonl").open("w") as file,
    ):
        for trial in range(args.repeat):
            for case in cases:
                if args.mode in {"fast", "compare"}:
                    screen = case.get("screen") or {}
                    displayed = screen.get("date") if screen.get("page") in habit_decisions.DATED_PAGES else None
                    row = await evaluate_fast(
                        case,
                        prereads[(case["fixture"], displayed)],
                        live=args.live,
                        threshold=args.threshold,
                    )
                    row["trial"] = trial + 1
                    fast_rows.append(row)
                    print(json.dumps(row), file=file, flush=True)
                if args.mode in {"agent", "compare"}:
                    row = await evaluate_agent(case, fixtures, live=args.live)
                    row["trial"] = trial + 1
                    agent_rows.append(row)
                    print(json.dumps(row), file=file, flush=True)

    summary: dict = {
        "mode": args.mode,
        "run_kind": run_kind,
        "dataset": args.dataset,
        "surface": args.surface,
        "threshold": args.threshold,
        "dataset_sha256": hashlib.sha256(dataset_path.read_bytes()).hexdigest(),
        "fixtures_sha256": hashlib.sha256(FIXTURES_PATH.read_bytes()).hexdigest(),
        "decisions_sha256": hashlib.sha256(Path(habit_decisions.__file__).read_bytes()).hexdigest(),
    }
    if fast_rows:
        summary["fast"] = summarize_fast(fast_rows)
    if agent_rows:
        summary["agent"] = summarize_agent(agent_rows)

    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(out)
    print(json.dumps(summary, indent=2))
    has_failures = bool(summary.get("fast", {}).get("failures") or summary.get("agent", {}).get("failures"))
    return int(has_failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
