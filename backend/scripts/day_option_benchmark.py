from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple
from unittest.mock import patch
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ai.chatgpt_chat import ChatGPTPlan
from app.ai.openai_chat import OpenAIChat
from app.core.config import get_settings
from app.models.assistant import AssistantAttempt
from app.models.battle_plan import Task, TaskStatus
from app.models.day import Day
from app.models.time_block import BlockLane, TimeBlock
from app.services import assistant_agent
from scripts.assistant_baseline import CAPABILITIES, NOW, TODAY
from scripts.day_ambient import snapshot
from scripts.day_scenarios import TYPES, date, setup
from scripts.presentation_eval import isolated_client
from scripts.presentation_fixtures import instant
from scripts.presentation_replay import FixtureModel

ROOT = Path(__file__).resolve().parents[2]
CASES = json.loads((ROOT / "benchmarks/day-options/cases.json").read_text())
CHATGPT_PLAN_DEFAULT_MODEL = "gpt-6.3-astra"
DAY_CAPS = [
    *CAPABILITIES,
    "ambient_v1",
    "tracking_boundary_v1",
    "questions_v1",
    "day_actions_v1",
    "day_ranges_v1",
    "day_option_actions_v1",
    "answer_reset_v1",
]


def load_env_file(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def setup_fixture(name: str, client, engine):
    if name in ("DP1", "DP2", "DP4", "AT14"):
        setup(name, client, engine)
        return
    setup("DP4", client, engine)
    with Session(engine) as db:
        today_row = db.scalar(select(Day).where(Day.date == TODAY))
        if today_row is None:
            today_row = Day(date=TODAY)
            db.add(today_row)
            db.flush()
        if name == "today_conflict":
            db.add(
                TimeBlock(
                    day_id=today_row.id,
                    lane=BlockLane.planned,
                    task_type_id=TYPES["Reading"],
                    start_minute=960,
                    end_minute=990,
                )
            )
        elif name == "today_lunch":
            db.add(
                TimeBlock(
                    day_id=today_row.id,
                    lane=BlockLane.planned,
                    task_type_id=TYPES["Lunch"],
                    start_minute=720,
                    end_minute=780,
                )
            )
        elif name == "ready_task":
            db.add(
                Task(
                    id=1,
                    title="Draft report",
                    task_type_id=TYPES["Writing"],
                    status=TaskStatus.open,
                    ready_to_plan=True,
                )
            )
        elif name == "morning_gaps":
            for kind, start, end in (("Writing", 540, 570), ("Study", 600, 660), ("Lunch", 690, 780)):
                db.add(
                    TimeBlock(
                        lane=BlockLane.actual,
                        task_type_id=TYPES[kind],
                        activity_source=f"fixture-{kind.lower()}",
                        start_at=instant(TODAY, start),
                        end_at=instant(TODAY, end),
                    )
                )
        else:
            raise ValueError(f"Unknown fixture: {name}")
        db.commit()


def scripted_turn1(case: dict) -> list[dict]:
    cid = case["id"]
    today_iso = TODAY.isoformat()
    tomorrow_iso = date(1).isoformat()
    if cid in ("DO01", "DO09", "DO10", "DO11"):
        return [
            dict(tool="read_activity", args=dict(lane="planned", when=today_iso)),
            dict(
                tool="ask_user",
                args=dict(
                    kind="single",
                    prompt="Reading is planned 16:00–16:30. Pick a free slot for Workout:",
                    choices=[
                        dict(
                            label="16:30–17:00",
                            command=dict(
                                action="create_planned_block",
                                date=today_iso,
                                start_minute=990,
                                end_minute=1020,
                                name="Workout",
                                task_type_id=TYPES["Workout"],
                            ),
                        ),
                        dict(
                            label="17:00–17:30",
                            command=dict(
                                action="create_planned_block",
                                date=today_iso,
                                start_minute=1020,
                                end_minute=1050,
                                name="Workout",
                                task_type_id=TYPES["Workout"],
                            ),
                        ),
                    ],
                ),
            ),
        ]
    if cid == "DO02":
        return [
            dict(tool="read_activity", args=dict(lane="planned", when=tomorrow_iso)),
            dict(
                tool="ask_user",
                args=dict(
                    kind="single",
                    prompt="Dinner overlaps 18:15–19:00. Move Workout to:",
                    choices=[
                        dict(
                            label="19:00–19:45",
                            command=dict(action="move_planned_block", block_id=1, start_minute=1140),
                        ),
                        dict(
                            label="20:00–20:45",
                            command=dict(action="move_planned_block", block_id=1, start_minute=1200),
                        ),
                        dict(label="Keep 16:00–16:45", command=dict(action="keep_unchanged")),
                    ],
                ),
            ),
        ]
    if cid == "DO03":
        return [
            dict(tool="read_activity", args=dict(lane="planned", when=today_iso)),
            dict(
                tool="ask_user",
                args=dict(
                    kind="time_range",
                    prompt="When should Gym be planned today?",
                    draft=dict(name="Gym", date=today_iso, start_minute=960, end_minute=1020),
                ),
            ),
        ]
    if cid == "DO04":
        return [
            dict(tool="read_tasks", args=dict(mode="search", query="Draft report")),
            dict(tool="read_activity", args=dict(lane="planned", when=today_iso)),
            dict(
                tool="ask_user",
                args=dict(
                    kind="time_range",
                    prompt="When should we schedule Draft report today?",
                    draft=dict(name="Draft report", date=today_iso, start_minute=960, end_minute=1020, task_id=1),
                ),
            ),
        ]
    if cid == "DO05":
        return [
            dict(tool="read_activity", args=dict(lane="planned", when=tomorrow_iso)),
            dict(
                tool="ask_user",
                args=dict(
                    kind="time",
                    prompt="What time should tomorrow's Workout start?",
                    template=dict(action="move_planned_block", block_id=1, date=tomorrow_iso),
                ),
            ),
        ]
    if cid == "DO06":
        return [
            dict(tool="read_activity", args=dict(lane="actual", when=today_iso)),
            dict(
                tool="ask_user",
                args=dict(
                    kind="single",
                    prompt="Which Reading session started 10 minutes later?",
                    choices=[
                        dict(
                            label="Morning (09:00–09:30)",
                            command=dict(action="edit_actual", actual_block_id=1, start_minute=550),
                        ),
                        dict(
                            label="Afternoon (13:00–13:30)",
                            command=dict(action="edit_actual", actual_block_id=2, start_minute=790),
                        ),
                    ],
                ),
            ),
        ]
    if cid == "DO07":
        return [
            dict(tool="read_untracked_gaps", args=dict(when=today_iso)),
            dict(
                tool="ask_user",
                args=dict(
                    kind="single",
                    prompt="Which morning gap should I log 30 minutes of Reading in?",
                    choices=[
                        dict(
                            label="09:30–10:00",
                            command=dict(
                                action="backfill_actual",
                                date=today_iso,
                                start_minute=570,
                                end_minute=600,
                                task_type_paths=["Reading"],
                            ),
                        ),
                        dict(
                            label="11:00–11:30",
                            command=dict(
                                action="backfill_actual",
                                date=today_iso,
                                start_minute=660,
                                end_minute=690,
                                task_type_paths=["Reading"],
                            ),
                        ),
                    ],
                ),
            ),
        ]
    if cid == "DO08":
        return [
            dict(
                tool="ask_user",
                args=dict(
                    kind="single",
                    prompt="Keep tomorrow evening free?",
                    options=["Yes", "No"],
                    recommended="Yes",
                ),
            )
        ]
    if cid == "DO12":
        return [
            dict(tool="read_activity", args=dict(lane="actual", when=today_iso)),
            dict(
                tool="ask_user",
                args=dict(
                    kind="single",
                    prompt="Which Reading recording should I delete?",
                    choices=[
                        dict(
                            label="Morning (09:00–09:30)",
                            command=dict(action="delete_actual", actual_block_id=1),
                        ),
                        dict(
                            label="Afternoon (13:00–13:30)",
                            command=dict(action="delete_actual", actual_block_id=2),
                        ),
                    ],
                ),
            ),
        ]
    raise ValueError(f"No scripted turn 1 for {cid}")


def scripted_turn2(case: dict) -> list[dict]:
    cid = case["id"]
    today_iso = TODAY.isoformat()
    if cid == "DO08":
        return [dict(answer="Okay, I'll keep tomorrow evening free without making any changes.")]
    if cid == "DO10":
        return [
            dict(tool="read_activity", args=dict(lane="planned", when=today_iso)),
            dict(
                tool="change_plan",
                args=dict(
                    change=dict(
                        action="create_planned_block",
                        date=dict(kind="absolute", date=today_iso),
                        start_minute=1140,
                        end_minute=1170,
                        name="Workout",
                        task_type_id=TYPES["Workout"],
                    )
                ),
            ),
            dict(answer="Scheduled Workout from 19:00 to 19:30."),
        ]
    if cid == "DO11":
        return [
            dict(tool="read_activity", args=dict(lane="planned", when=today_iso)),
            dict(
                tool="ask_user",
                args=dict(
                    kind="single",
                    prompt="16:30–17:00 is now occupied. Pick another slot for Workout:",
                    choices=[
                        dict(
                            label="17:00–17:30",
                            command=dict(
                                action="create_planned_block",
                                date=today_iso,
                                start_minute=1020,
                                end_minute=1050,
                                name="Workout",
                                task_type_id=TYPES["Workout"],
                            ),
                        ),
                        dict(
                            label="17:30–18:00",
                            command=dict(
                                action="create_planned_block",
                                date=today_iso,
                                start_minute=1050,
                                end_minute=1080,
                                name="Workout",
                                task_type_id=TYPES["Workout"],
                            ),
                        ),
                    ],
                ),
            ),
        ]
    return [dict(answer="Unexpected LLM call on direct option execution.")]


@contextmanager
def counted_model(provider: str, model_id: str | None, steps: list[dict] | None, env: dict[str, str]):
    counter = {"calls": 0, "usage": []}
    if provider == "scripted":
        chat = FixtureModel(steps=steps or [])
    elif provider == "openai":
        key = env.get("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")
        if not key:
            raise RuntimeError("OPENAI_API_KEY is required for --provider openai")
        chat = OpenAIChat(model=model_id or "gpt-6.1-terra", key=SecretStr(key), usage=counter["usage"])
    elif provider == "openrouter":
        from langchain_openrouter import ChatOpenRouter

        key = env.get("OPENROUTER_API_KEY") or os.getenv("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY is required for --provider openrouter")
        chat = ChatOpenRouter(
            model=model_id or "z-ai/glm-5.3-flash",
            api_key=SecretStr(key),
            max_tokens=4096,
            max_retries=0,
            timeout=110000,
        )
        chat.client.sdk_configuration.retry_config = None
    elif provider == "chatgpt_plan":
        chat = ChatGPTPlan(model=model_id or CHATGPT_PLAN_DEFAULT_MODEL, timeout=110)
    else:
        raise ValueError(f"Unknown provider: {provider}")

    original_astream = type(chat)._astream

    async def counting_astream(self, *args, **kwargs):
        counter["calls"] += 1
        async for chunk in original_astream(self, *args, **kwargs):
            yield chunk

    with (
        patch.object(type(chat), "_astream", counting_astream),
        patch.object(assistant_agent, "create_models", return_value=[chat]),
    ):
        yield counter


def decode_sse(text: str) -> list[tuple[str, dict]]:
    return [(kind, json.loads(data)) for kind, data in re.findall(r"event: (\w+)\ndata: (.+)", text)]


class SelectedReply(NamedTuple):
    message: str
    selected_range: dict[str, Any] | None = None
    chosen_binding_entry: dict[str, Any] | None = None


def select_reply(case: dict, question: dict, bindings: dict | None) -> SelectedReply:
    spec = case["reply"]
    if "selected_range_edit" in spec:
        draft = question.get("draft")
        if not draft:
            return SelectedReply(message="Schedule it")
        edited = {**draft, **spec["selected_range_edit"]}
        sh, sm = divmod(edited["start_minute"], 60)
        eh, em = divmod(edited["end_minute"], 60)
        msg = f"Schedule {edited['name']} on {edited['date']} from {sh:02d}:{sm:02d} to {eh:02d}:{em:02d}. Keep other blocks unchanged."
        return SelectedReply(
            message=msg,
            selected_range=edited,
            chosen_binding_entry={"kind": "plan", "command": {"action": "create_planned_block", **edited}},
        )
    if "message" in spec:
        return SelectedReply(message=spec["message"])
    pick = spec["pick"]
    options = question.get("options") or []
    choices = (bindings or {}).get("choices") or {}
    if pick == "first_option":
        label = options[0] if options else "Yes"
        return SelectedReply(message=label, chosen_binding_entry=choices.get(label))
    if pick.startswith("action:"):
        target_action = pick.split(":", 1)[1]
        for label, entry in choices.items():
            if entry.get("kind") == "plan" and entry["command"].get("action") == target_action:
                return SelectedReply(message=label, chosen_binding_entry=entry)
        label = options[0] if options else ""
        return SelectedReply(message=label, chosen_binding_entry=choices.get(label))
    if pick.startswith("actual_block:"):
        target_id = int(pick.split(":", 1)[1])
        for label, entry in choices.items():
            if entry.get("kind") == "tracking" and entry["args"].get("actual_block_id") == target_id:
                return SelectedReply(message=label, chosen_binding_entry=entry)
        for label in options:
            if re.search(r"afternoon|13:00|1:00", label, re.I):
                return SelectedReply(message=label, chosen_binding_entry=choices.get(label))
        label = options[-1] if options else ""
        return SelectedReply(message=label, chosen_binding_entry=choices.get(label))
    if pick.startswith("backfill_hour:"):
        target_hour = int(pick.split(":", 1)[1])
        for label, entry in choices.items():
            if entry.get("kind") == "tracking" and entry["args"].get("hour") == target_hour:
                return SelectedReply(message=label, chosen_binding_entry=entry)
        for label in options:
            if f"{target_hour}:00" in label:
                return SelectedReply(message=label, chosen_binding_entry=choices.get(label))
        label = options[-1] if options else ""
        return SelectedReply(message=label, chosen_binding_entry=choices.get(label))
    raise ValueError(f"Unknown pick spec: {pick}")


def verify_turn1(case: dict, question: dict | None, bindings: dict | None, changed: bool) -> list[str]:
    failures = []
    if changed:
        failures.append("turn1_unexpected_write")
    exp = case["expect_turn1"]
    if not question:
        return [*failures, "turn1_missed_question"]
    if question.get("kind") != exp["kind"]:
        failures.append(f"turn1_wrong_kind:{question.get('kind')}!={exp['kind']}")
    actual_mode = bindings.get("mode") if bindings else None
    if actual_mode != exp["bound_mode"]:
        failures.append(f"turn1_wrong_bound_mode:{actual_mode}!={exp['bound_mode']}")
    if exp["bound_mode"] is None and question.get("direct_actions"):
        failures.append("turn1_unexpected_direct_actions_flag")
    if exp["bound_mode"] is not None and not question.get("direct_actions"):
        failures.append("turn1_missing_direct_actions_flag")
    if "require_action" in exp and bindings:
        if bindings["mode"] == "choices":
            actions = {e["command"]["action"] for e in bindings["choices"].values() if e["kind"] == "plan"}
            if exp["require_action"] not in actions:
                failures.append(f"turn1_missing_action:{exp['require_action']}")
        elif bindings["mode"] == "template":
            if bindings["template"].get("action") != exp["require_action"]:
                failures.append(f"turn1_wrong_template_action:{bindings['template'].get('action')}")
    if "require_tool" in exp and bindings and bindings["mode"] == "choices":
        tools = {e["tool"] for e in bindings["choices"].values() if e["kind"] == "tracking"}
        if exp["require_tool"] not in tools:
            failures.append(f"turn1_missing_tool:{exp['require_tool']}")
    if "require_task_id" in exp and bindings and bindings["mode"] == "time_range":
        if (bindings.get("extra") or {}).get("task_id") != exp["require_task_id"]:
            failures.append(f"turn1_missing_task_id:{(bindings.get('extra') or {}).get('task_id')}")
    return failures


def added_non_overlapping_planned_block(before: dict, after: dict) -> bool:
    previous, current = before["blocks"], after["blocks"]
    added_ids = current.keys() - previous.keys()
    if len(added_ids) != 1 or any(current.get(block_id) != block for block_id, block in previous.items()):
        return False
    lane, _, start, end, *_ = current[next(iter(added_ids))]
    return lane == "planned" and start < end and not any(
        other[0] == "planned" and other[2] < end and start < other[3] for other in previous.values()
    )


def confirm_planned_change(client, engine, proposal: dict) -> dict | None:
    result = client.post(f"/assistant/planning-proposals/{proposal['proposal_id']}/confirm")
    if result.is_success and result.json().get("status") == "applied":
        return snapshot(engine)
    return None


def verify_turn2(
    case: dict,
    events: list[tuple[str, dict]],
    before: dict,
    after: dict,
    model_calls: int,
    chosen: dict | None,
    injected_slot: tuple[int, int] | None,
    *,
    confirm_plan: Callable[[dict], dict | None],
) -> list[str]:
    failures = []
    exp = case["expect_turn2"]
    receipts = [data for kind, data in events if kind == "tracking_result"]
    proposals = [(kind, data) for kind, data in events if kind.endswith("_proposal")]
    if "max_model_calls" in exp and model_calls > exp["max_model_calls"]:
        failures.append(f"turn2_unexpected_llm_calls:{model_calls}")
    if "min_model_calls" in exp and model_calls < exp["min_model_calls"]:
        failures.append(f"turn2_expected_llm_fallback:{model_calls}")

    outcome = exp["outcome"]
    if outcome == "executed":
        if not receipts or receipts[0].get("status") != "recorded":
            failures.append("turn2_missing_execution_receipt")
        if proposals:
            failures.append("turn2_unexpected_proposal")
    elif outcome == "proposal":
        expected_kind = exp["proposal_kind"]
        if [k for k, _ in proposals] != [expected_kind]:
            failures.append(f"turn2_wrong_proposals:{[k for k, _ in proposals]}")
        if receipts:
            failures.append("turn2_unexpected_auto_execution")
    elif outcome == "no_write":
        if receipts or proposals:
            failures.append("turn2_unexpected_write_or_proposal")
    elif outcome == "stale_fallback":
        if proposals:
            if receipts or before != after or [kind for kind, _ in proposals] != ["planning_proposal"]:
                failures.append("turn2_unexpected_stale_fallback_proposal")
            elif (confirmed := confirm_plan(proposals[0][1])) is None or not added_non_overlapping_planned_block(before, confirmed):
                failures.append("turn2_unverified_stale_fallback_proposal")
        elif receipts or before != after:
            if [r.get("status") for r in receipts] != ["recorded"] or not added_non_overlapping_planned_block(before, after):
                failures.append("turn2_unverified_stale_fallback_save")
        elif not any(data.get("ask_user") or (kind == "text_delta" and data.get("text", "").strip()) for kind, data in events):
            failures.append("turn2_missing_stale_fallback_response")

    check = exp["verify"]
    if check == "unchanged":
        if before != after:
            failures.append("turn2_db_changed")
    elif check == "created_matches_bound_slot":
        new_ids = set(after["blocks"]) - set(before["blocks"])
        if len(new_ids) != 1 or not chosen:
            failures.append("turn2_wrong_created_count")
        else:
            row = after["blocks"][next(iter(new_ids))]
            cmd = chosen["command"]
            if row[0] != "planned" or row[2] != cmd["start_minute"] or row[3] != cmd["end_minute"]:
                failures.append(f"turn2_wrong_slot:{row}!={cmd}")
    elif check == "moved_matches_bound_slot":
        if not chosen or 1 not in after["blocks"]:
            failures.append("turn2_missing_moved_block")
        else:
            row = after["blocks"][1]
            expected_start = 1440 + chosen["command"]["start_minute"]
            if row[2] != expected_start or row[3] != expected_start + 45:
                failures.append(f"turn2_wrong_moved_slot:{row}")
            if after["blocks"].get(2) != before["blocks"].get(2):
                failures.append("turn2_corrupted_other_block")
    elif check == "created_range":
        er = exp["expected_range"]
        new_ids = set(after["blocks"]) - set(before["blocks"])
        if len(new_ids) != 1:
            failures.append("turn2_wrong_created_count")
        else:
            row = after["blocks"][next(iter(new_ids))]
            off = er["offset"] * 1440
            if row[0] != "planned" or row[2] != off + er["start_minute"] or row[3] != off + er["end_minute"]:
                failures.append(f"turn2_wrong_range:{row}")
    elif check == "created_linked_task":
        er = exp["expected_range"]
        new_ids = set(after["blocks"]) - set(before["blocks"])
        if len(new_ids) != 1:
            failures.append("turn2_wrong_created_count")
        else:
            row = after["blocks"][next(iter(new_ids))]
            if row[0] != "planned" or row[2] != er["start_minute"] or row[3] != er["end_minute"] or row[5] != er["task_id"]:
                failures.append(f"turn2_wrong_linked_task:{row}")
    elif check == "moved_to":
        er = exp["expected_range"]
        row = after["blocks"].get(er["block_id"])
        off = er["offset"] * 1440
        if not row or row[2] != off + er["start_minute"] or row[3] != off + er["end_minute"]:
            failures.append(f"turn2_wrong_moved_to:{row}")
    elif check == "edited_actual_2_to_1310":
        expected = Counter(
            [
                ("actual", "Reading", 540.0, 570.0, None, None),
                ("actual", "Reading", 790.0, 810.0, None, None),
            ]
        )
        if Counter(after["blocks"].values()) != expected:
            failures.append(f"turn2_wrong_actual_edit:{list(after['blocks'].values())}")
    elif check == "backfilled_1100_1130":
        new_ids = set(after["blocks"]) - set(before["blocks"])
        if len(new_ids) != 1:
            failures.append("turn2_wrong_backfill_count")
        else:
            row = after["blocks"][next(iter(new_ids))]
            if row[0] != "actual" or row[1] != "Reading" or row[2] != 660 or row[3] != 690:
                failures.append(f"turn2_wrong_backfill:{row}")
    elif check == "no_overlap_with_injected":
        if injected_slot:
            istart, iend = injected_slot
            planned = [row for row in after["blocks"].values() if row[0] == "planned"]
            overlapping = [row for row in planned if row[2] < iend and row[3] > istart]
            if len(overlapping) != 1:
                failures.append(f"turn2_injected_slot_corrupted:{overlapping}")
    return failures


def run_case(case: dict, provider: str = "scripted", model_id: str | None = None, env: dict[str, str] | None = None) -> dict:
    env = env or {}
    report = dict(case=case["id"], name=case["name"], provider=provider, model=model_id, failures=[])
    with isolated_client(NOW.isoformat()) as (client, engine), ExitStack() as stack:
        for key in ("subq_api_key", "jev_api_key", "openai_api_key", "assistant_policy_path"):
            stack.enter_context(patch.object(get_settings(), key, None))
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        setup_fixture(case["fixture"], client, engine)
        chat = client.post(
            "/assistant/conversations",
            json=dict(surface="ambient", capabilities=DAY_CAPS),
        ).raise_for_status()
        path = "/assistant/conversations/" + chat.json()["conversation_id"]
        screen = dict(page="day", date=date(case["screen_offset"]).isoformat())
        tracking_mode = "confirm" if case.get("always_confirm") else "review_later"

        before1 = snapshot(engine)
        run1 = str(uuid4())
        t0 = time.monotonic()
        with counted_model(provider, model_id, scripted_turn1(case) if provider == "scripted" else None, env) as c1:
            resp1 = client.post(
                path + "/messages",
                json=dict(
                    run_id=run1,
                    message=case["prompt"],
                    screen=screen,
                    capabilities=DAY_CAPS,
                    input_mode="voice",
                    tracking_mode=tracking_mode,
                ),
            ).raise_for_status()
        t1_secs = round(time.monotonic() - t0, 3)
        events1 = decode_sse(resp1.text)
        if not events1 or events1[-1][0] != "completed":
            report["failures"].append("turn1_incomplete")
            report["turn1_events"] = events1[-2:]
            return report
        client.post(f"{path}/runs/{run1}/ack").raise_for_status()
        questions = [data["ask_user"] for _, data in events1 if data.get("ask_user")]
        question = questions[0] if questions else None
        with Session(engine) as db:
            row1 = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run1))
            inputs1 = row1.context_inputs or {}
            bindings = inputs1.get("day_option_bindings")
            read_errors1 = inputs1.get("read_errors", [])
        after1 = snapshot(engine)
        t1_failures = verify_turn1(case, question, bindings, before1 != after1)
        report["turn1"] = dict(
            seconds=t1_secs,
            model_calls=c1["calls"],
            usage=c1["usage"],
            read_errors=read_errors1,
            question=question,
            bound_mode=bindings.get("mode") if bindings else None,
            failures=t1_failures,
        )
        report["failures"].extend(t1_failures)
        if t1_failures:
            return report

        reply = select_reply(case, question, bindings)
        chosen = reply.chosen_binding_entry
        injected_slot = None
        if case.get("inject_conflict_on_chosen") and chosen and chosen.get("kind") == "plan":
            cmd = chosen["command"]
            injected_slot = (cmd["start_minute"], cmd["end_minute"])
            with Session(engine) as db:
                day_row = db.scalar(select(Day).where(Day.date == TODAY))
                db.add(
                    TimeBlock(
                        day_id=day_row.id,
                        lane=BlockLane.planned,
                        task_type_id=TYPES["Standup"],
                        start_minute=cmd["start_minute"],
                        end_minute=cmd["end_minute"],
                    )
                )
                db.commit()

        before2 = snapshot(engine)
        run2 = str(uuid4())
        t0 = time.monotonic()
        with counted_model(provider, model_id, scripted_turn2(case) if provider == "scripted" else None, env) as c2:
            resp2 = client.post(
                path + "/messages",
                json=dict(
                    run_id=run2,
                    message=reply.message,
                    reply_to=run1,
                    selected_range=reply.selected_range,
                    continue_day_scheduling=not case.get("always_confirm", False),
                    screen=screen,
                    capabilities=DAY_CAPS,
                    input_mode="text",
                    tracking_mode="confirm",
                ),
            ).raise_for_status()
        t2_secs = round(time.monotonic() - t0, 3)
        events2 = decode_sse(resp2.text)
        if not events2 or events2[-1][0] != "completed":
            report["failures"].append("turn2_incomplete")
            report["turn2_events"] = events2[-2:]
            return report
        client.post(f"{path}/runs/{run2}/ack").raise_for_status()
        after2 = snapshot(engine)
        t2_failures = verify_turn2(
            case, events2, before2, after2, c2["calls"], chosen, injected_slot,
            confirm_plan=partial(confirm_planned_change, client, engine),
        )

        undo_ok = None
        if case["expect_turn2"].get("check_undo") and not t2_failures:
            undo_resp = client.post(f"/assistant/runs/{run2}/undo")
            if undo_resp.status_code != 200:
                t2_failures.append(f"turn2_undo_failed:{undo_resp.status_code}")
                undo_ok = False
            else:
                restored = snapshot(engine)
                undo_ok = (
                    Counter(restored["blocks"].values()) == Counter(before2["blocks"].values())
                    and restored["tasks"] == before2["tasks"]
                )
                if not undo_ok:
                    t2_failures.append("turn2_undo_state_mismatch")

        report["turn2"] = dict(
            seconds=t2_secs,
            model_calls=c2["calls"],
            usage=c2["usage"],
            reply_message=reply.message,
            selected_range=reply.selected_range,
            undo_ok=undo_ok,
            failures=t2_failures,
        )
        report["failures"].extend(t2_failures)
    return report


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate action-bound Day questions (day_option_actions_v1) offline or against live models.",
        allow_abbrev=False,
    )
    parser.add_argument("--provider", choices=("scripted", "openai", "openrouter", "chatgpt_plan"), default="scripted")
    parser.add_argument("--model", help="Live model ID for openai, openrouter, or chatgpt_plan")
    parser.add_argument("--allow-expensive", action="store_true", help="Allow Astra only when the user explicitly requests it")
    parser.add_argument("--case", choices=[c["id"] for c in CASES])
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--env-file", type=Path, help="Optional .env file to load provider keys from")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    model = args.model or (CHATGPT_PLAN_DEFAULT_MODEL if args.provider == "chatgpt_plan" else "")
    if "astra" in model.casefold() and not args.allow_expensive:
        parser.error("Refusing to run expensive model (gpt-6.3-astra) without --allow-expensive. Only run it when the user explicitly requests it.")

    env = load_env_file(args.env_file) if args.env_file and args.env_file.exists() else {}
    selected = [c for c in CASES if not args.case or c["id"] == args.case]
    rows = []
    for rep in range(1, args.repeat + 1):
        for case in selected:
            row = run_case(case, provider=args.provider, model_id=args.model, env=env)
            row["repeat"] = rep
            rows.append(row)
            t1 = row.get("turn1", {})
            t2 = row.get("turn2", {})
            status = "PASS" if not row["failures"] else "FAIL: " + ", ".join(row["failures"])
            print(
                f"[{rep}] {case['id']} ({t1.get('model_calls', '-')}->{t2.get('model_calls', '-')} calls, "
                f"{t1.get('seconds', '-')}s->{t2.get('seconds', '-')}s, "
                f"t1_errs={len(t1.get('read_errors', []))}) {status}",
                flush=True,
            )

    summary = dict(
        provider=args.provider,
        model=args.model,
        repeats=args.repeat,
        passed=sum(not r["failures"] for r in rows),
        total=len(rows),
        failures=Counter(f for r in rows for f in r["failures"]),
        results=rows,
    )
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"\nSummary ({args.provider}/{args.model or 'fixture'}): {summary['passed']}/{summary['total']} passed", dict(summary["failures"]))
    return int(summary["passed"] != summary["total"])


if __name__ == "__main__":
    raise SystemExit(main())
