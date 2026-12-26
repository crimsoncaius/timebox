"""LangChain tools for Habits, Time Goals and settings (ADR 0028).

Read tools are always available. Proposal tools are bound only for conversations that
negotiated ``domain_proposals_v1``, because older clients reject unknown stream events.
"""
from __future__ import annotations

import asyncio
import json

from langchain_core.tools import tool

from app.schemas.workouts import Command
from app.services import assistant_domain_proposals as proposals
from app.services.assistant_domain_proposals import (
    ProposeHabitTicksArgs,
    ProposeSettingArgs,
    ProposeTimeGoalArgs,
)
from app.services.assistant_domain_reads import (
    ReadHabitsArgs,
    ReadSettingsArgs,
    ReadTimeGoalsArgs,
    read_habits,
    read_settings,
    read_time_goals,
)

CAPABILITY = "domain_proposals_v1"

READ_PROMPT = """
Use read_habits for Habits and their Habit Periods in one Calendar Week (week: this_week, last_week or a date in it).
Period states: met, missed, open, excused, upcoming; partial is a missed daily quota with some sessions; count/empty are
weekly or monthly quota days with or without recorded sessions. A series with tracked false only heads its Checklist
Item Habits. There is no late outcome. read_habits never changes a Habit outcome.
Use read_time_goals for Time Goals: current and next targets, active/upcoming/ended lifecycle, and period progress
derived from Actual Blocks of the Task Type and its descendants (outcomes met, missed, in_progress, excused, upcoming).
Use read_settings for the Reporting Time Zone (all devices) and the sending device's Focus, Inactivity Prompt, Daily
Reminder and Planned Block Reminder settings. If the device did not report them, say they are unknown here.
"""

PROPOSAL_PROMPT = """
Habit ticks: call propose_habit_ticks with template_id (plus item_id for a Checklist Item Habit) from read_habits,
action tick or untick, and date as a DateIntent: {"kind":"absolute","date":"YYYY-MM-DD"}, {"kind":"day_offset","days":-1}
for yesterday, or {"kind":"weekday","weekday":1,"week_offset":0} (Monday=1 to Sunday=7). Read habits first for IDs unless
habits_preread_v1 already covers that week.
For a quota Habit, set count to the number of sessions to add (tick) or remove (untick) on that date. Count defaults
to 1. "I did three sessions yesterday" is one tick entry with count 3. Use one entry per Habit and date and include
all requested dates in one proposal. Scheduled and Checklist Item Habits use count 1.
Never record future days. Backdated ticks record Task Completions dated that day.
Use Habit ticks for Habit credit. If an ambiguous request to log an activity could mean either Habit credit or
recorded time, clarify which the user wants before proposing either change.
Time Goals: call propose_time_goal with action create (task_type_path, target_minutes, optional unit day/week/month,
interval, start DateIntent), change_target (goal_id, target_minutes; it takes effect next period), replace (goal_id plus
changed fields; the current goal ends today and a new one starts today) or delete (goal_id; removes its history, so
offer replace to keep history). Read time goals first for IDs.
Settings: call propose_setting with setting reporting_timezone (timezone, IANA, all devices), or device-local
focus_keep_awake (enabled), inactivity_prompts (enabled, threshold_minutes 15-480), day_planning_reminder or
day_review_reminder (enabled, time HH:MM), planned_block_reminders (enabled, lead_minutes 0, 1, 5, 10, 15 or 30).
For an explicit, unambiguous Habit, Time Goal or setting change you MUST call its proposal tool in this response after
any reads. The user confirms it in the app: never say the change was made. If the tool returns an error, explain that
no proposal is available.
"""


def current_context():
    from app.services.assistant_agent import task_read_context

    return task_read_context.get()


def proposals_enabled() -> bool:
    context = current_context()
    return bool(context and context.get("domain_proposals"))


def _invalid(name):
    return lambda error: json.dumps({"error": f"Invalid {name} arguments: " + "; ".join(e["msg"] for e in error.errors())})


async def _read(function, *args):
    try:
        return await asyncio.to_thread(function, *args)
    except ValueError as error:
        return {"error": str(error)}


@tool("read_habits", args_schema=ReadHabitsArgs)
async def read_habits_tool(**arguments) -> dict:
    """Read Habits, their Habit Periods and Checklist Item Habits for one Calendar Week. No Habit changes."""
    return await _read(read_habits, ReadHabitsArgs.model_validate(arguments))


@tool("read_time_goals", args_schema=ReadTimeGoalsArgs)
async def read_time_goals_tool(**arguments) -> dict:
    """Read Time Goals: targets, lifecycle (active/upcoming/ended) and period progress from Actual Blocks."""
    return await _read(read_time_goals, ReadTimeGoalsArgs.model_validate(arguments))


@tool("read_settings", args_schema=ReadSettingsArgs)
async def read_settings_tool(**arguments) -> dict:
    """Read the Reporting Time Zone and this device's reported Focus, check-in and reminder settings."""
    context = current_context() or {}
    return await _read(read_settings, context.get("device_settings"))


def proposal_tool(name, args_model, kind, description):
    @tool(name, args_schema=args_model, response_format="content_and_artifact")
    async def run(**arguments):
        """Propose a change for the user to confirm."""
        context = current_context()
        if context is None or not context.get("run_id") or not context.get("domain_proposals"):
            return json.dumps({"error": "A saved running conversation that supports these proposals is required."}), None
        try:
            args = args_model.model_validate(arguments)
            if kind == "habit_ticks" and context.get("replace_habit_review"):
                from app.services import assistant_commands

                replacement = await asyncio.to_thread(assistant_commands._replace, args, context["conversation_id"],
                    context["run_id"], context["sent_at"], context["replace_habit_review"])
                if "proposal" not in replacement:
                    raise ValueError(replacement["text"])
                result = replacement["proposal"]
            else:
                result = await asyncio.to_thread(proposals.propose, kind, args, context["conversation_id"],
                                                 context["run_id"], context["sent_at"], device=context.get("device_settings"))
        except ValueError as error:
            return json.dumps({"error": str(error)}), None
        except Exception:
            return json.dumps({"error": "The proposal could not be saved. No confirmable proposal is available."}), None
        view = {"proposal_id": result["proposal_id"], "status": "pending", "applier": result["applier"],
                "title": result["title"], "changes": [c["summary"] for c in result["changes"]], "notes": result["notes"],
                "confirmation": "The user confirms this in the app" + (" on this device." if result["applier"] == "device" else ".")}
        return json.dumps(view), result

    run.description = description
    run.handle_validation_error = _invalid(name)
    return run


READ_TOOLS = (read_habits_tool, read_time_goals_tool, read_settings_tool)
PROPOSAL_TOOLS = (
    proposal_tool("propose_habit_ticks", ProposeHabitTicksArgs, "habit_ticks",
                  "Propose ticking or unticking Habit days, including multiple quota sessions on one date. The user must confirm."),
    proposal_tool("propose_time_goal", ProposeTimeGoalArgs, "time_goal",
                  "Propose creating, retargeting, replacing or deleting one Time Goal. The user must confirm."),
    proposal_tool("propose_setting", ProposeSettingArgs, "setting",
                  "Propose changing the Reporting Time Zone or one device-local setting. The user must confirm."),
)
WORKOUT = proposal_tool("record_workout", Command, "workout",
    "Request one workout change. Read first, pass a fresh operation UUID, revision and action. "
    "Start uses at for a backdated start or switch, otherwise it starts on confirmation. "
    "Use expected_current when switching. Use exercises only for an add batch. "
    "Use update with notes to replace workout notes or include exercise for exercise notes. "
    "Omit notes to preserve them. Empty notes clear them. "
    "Log sets together by workout and exercise ID. Edit replaces one full set by set_id. "
    "Log with add_if_missing=true to add a known exercise with its first sets. "
    "Historical accepts offset-aware start, end and optional exercise and sets. "
    "Ask about unclear references. Settings are user-only. Never guess measurements.")
PROPOSAL_NAMES = frozenset(t.name for t in (*PROPOSAL_TOOLS, WORKOUT))


def prompt(enabled: bool) -> str:
    return READ_PROMPT + (PROPOSAL_PROMPT if enabled else "")
