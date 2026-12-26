"""Structural check that proposal wording is backed by a proposal tool result (issue #299).

The prompt alone cannot stop a model from inviting confirmation, or printing
tool arguments as prose, without calling the proposal tool. A tool-free answer
is checked here before it can complete. A violation gets one corrective model
call; a repeated violation fails the attempt instead of completing silently.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.services.assistant_proposal_policy import DAY_ACTIONS

TRACKING = "propose_tracking"
TASKS = "propose_task_changes"
# Every proposal tool; the first two are the ones prose claims are attributed to (other kinds stay ambiguous).
PROPOSAL_TOOLS = (TRACKING, TASKS, "propose_actual_block_change", "propose_planning_change",
                  "propose_habit_ticks", "propose_time_goal", "propose_setting", "record_workout", *DAY_ACTIONS)
TASK_OPERATIONS = {"create_task", "patch_task", "add_subtask", "rename_subtask", "set_subtask_checked",
                   "complete_now", "complete_at", "reopen_task"}

ADVERB = r"\s+(?:now\s+|just\s+|also\s+|go ahead and\s+)?"
DONE = r"\b(?:i've|i have|i've just|i just|i'm|i am)" + ADVERB
PROMISED = r"\b(?:i'll|i will|i'm going to|i am going to|let me)" + ADVERB
CHANGE_WORDS = r"(?:proposal|change|changes|switch|tracking|stop|rename|update|edit)"
PROPOSE = r"(?:propose|proposing|proposed|queue|queueing|queued|submit|submitting|submitted)\b"
PREPARE = r"(?:set(?:ting)? up|prepare|preparing|prepared|draft|drafting|drafted)\b[^.!?\n]{0,40}\b" + CHANGE_WORDS + r"\b"
# Claims that a proposal exists now, or invitations to confirm one.
CLAIMS = [re.compile(pattern, re.IGNORECASE) for pattern in (
    DONE + PROPOSE,  # "I've proposed a switch", "I'm proposing tracking shower"
    DONE + PREPARE,  # "I've prepared the changes"
    r"\b(?:you can|you may|just|simply|please|tap(?: to)?|go ahead and)\s+(?:confirm|approve)\s+"
    r"(?:it|this|that|them|these|the (?:switch|change|changes|proposal|tracking|stop|track|update|edits?|creation))\b",
    r"\bconfirm(?:ing)?\b[^.!?\n]{0,30}\b(?:below|in the app|on the card)\b",
    r"\btap confirm\b",
    r"\bconfirm to (?:apply|start|switch|stop|create|save|track|rename|update)\b",
    r"\bhere(?:'s| is) (?:the|a|your) proposal\b",
)]
# Promises are also claims, unless the reply asks a question: "Which Task Type
# should I use? Once you confirm, I'll propose it." is a legitimate clarification.
PROMISES = [re.compile(pattern, re.IGNORECASE) for pattern in (
    PROMISED + PROPOSE,  # "I'll propose tracking administration"
    PROMISED + PREPARE,
    r"\b(?:once|when|after) you confirm\b",
)]
TRACKING_WORDS = re.compile(r"\b(?:track|tracking|switch|switching|stop|stopped|stopping|activity|started|starting)\b", re.IGNORECASE)
TASK_WORDS = re.compile(r"\b(?:task|tasks|subtask|subtasks|deadline|rename|project|description|reminder)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Violation:
    reason: str
    tool: str | None  # The proposal tool the reply was about, when it is clear.
    structured: bool  # The reply contained tool arguments or a tool name: force that tool.


class MissingProposalError(RuntimeError):
    public_message = ("The Assistant described a proposal but did not create one, so there is nothing to "
                      "confirm. Please retry.")

    def __init__(self):
        super().__init__(self.public_message)


def _normalize(text: str) -> str:
    return text.replace("’", "'").replace("‘", "'")


def _objects(text: str):
    decoder = json.JSONDecoder()
    position = text.find("{")
    while position >= 0:
        try:
            value, end = decoder.raw_decode(text, position)
        except ValueError:
            position = text.find("{", position + 1)
            continue
        yield value
        position = text.find("{", end)


def _shape(value) -> str | None:
    """Which proposal tool a JSON object's shape belongs to, if any."""
    if not isinstance(value, dict):
        return None
    name = value.get("name") or value.get("tool") or value.get("function")
    if isinstance(name, dict):
        name = name.get("name")
    if name in PROPOSAL_TOOLS:
        return name
    if value.get("action") in ("track", "stop") or "task_type_paths" in value or "minutes_ago" in value:
        return TRACKING
    operations = value.get("operations")
    if isinstance(operations, list) and any(isinstance(o, dict) and "op" in o for o in operations):
        return TASKS
    if value.get("op") in TASK_OPERATIONS:
        return TASKS
    for nested in ("arguments", "args", "parameters", "input"):
        if isinstance(value.get(nested), dict) and (shape := _shape(value[nested])):
            return shape
    return None


def check(text: str, tools: set[str]) -> Violation | None:
    """Classify a tool-free answer written while no valid proposal exists in this response.

    `tools` are the proposal tools offered to this conversation; their order of
    preference decides an ambiguous prose claim.
    """
    text = _normalize(text or "")
    if not text.strip():
        return None
    for name in PROPOSAL_TOOLS:
        if name in text:
            return Violation("tool name in answer text", name if name in tools else None, True)
    for value in _objects(text):
        if shape := _shape(value):
            return Violation("proposal arguments written as text", shape if shape in tools else None, True)
    claimed = any(pattern.search(text) for pattern in CLAIMS)
    if not claimed and "?" not in text:
        claimed = any(pattern.search(text) for pattern in PROMISES)
    if not claimed:
        return None
    tracking = TRACKING in tools and bool(TRACKING_WORDS.search(text))
    tasks = TASKS in tools and bool(TASK_WORDS.search(text))
    tool = TRACKING if tracking and not tasks else TASKS if tasks and not tracking else None
    if tool is None and len(tools) == 1:
        tool = next(iter(tools))
    return Violation("proposal or confirmation claimed without a proposal", tool, False)


def correction(violation: Violation, available: set[str]) -> str:
    """Server instruction for the single corrective model call."""
    lead = ("Server check (not from the user): your last reply described or offered a proposal, or asked the user "
            "to confirm one, but no valid proposal exists in this response, so there is nothing to confirm. ")
    tool = violation.tool if violation.tool in available else None
    if tool and violation.structured:
        return lead + f"Call {tool} now with the arguments you intended, without prose."
    if tool:
        return lead + (f"If the user's request needs it, call {tool} now with valid arguments and no prose. "
                       "Otherwise reply again without saying you proposed or prepared anything and without "
                       "inviting confirmation.")
    if available:
        names = " or ".join(sorted(available))
        return lead + (f"If the user's request needs a proposal, call {names} now. Otherwise reply again without "
                       "saying you proposed or prepared anything and without inviting confirmation.")
    return lead + ("No proposal can be created now. Reply again without saying a proposal was made and without "
                   "inviting confirmation; if a proposal failed, say that no proposal is available.")
