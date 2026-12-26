from __future__ import annotations

import datetime as dt
import re
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import BaseModel, Field, model_validator

from app.core.time import utc_now
from app.db.session import get_engine
from app.models.task_type import TaskType
from app.services import assistant_changes, assistant_plan_changes, day_service
from app.services import assistant_tracking_v2 as tracking_v2
from app.services.assistant_db import assistant_session
from app.services.assistant_questions import DayQuestion, DraftRange, Label
from app.services.assistant_tasks import SavedId, Strict

StartMinute = Annotated[int, Field(strict=True, ge=0, lt=1440)]
EndMinute = Annotated[int, Field(strict=True, ge=1, le=1440)]
DurationMinutes = Annotated[int, Field(strict=True, ge=1, le=1440)]
LocalDate = Annotated[dt.date, Field(strict=False)]
BlockName = Annotated[str, Field(min_length=1, max_length=500)]
SupportingNote = Annotated[str, Field(max_length=4000)]
TypePath = Annotated[str, Field(min_length=1, max_length=200)]
StartOccurrence = Annotated[
    Literal["first", "second"],
    Field(description="With duration_minutes only, when the clocks go back and start_minute occurs twice that day."),
]


class CreatePlannedOption(Strict):
    action: Literal["create_planned_block"]
    date: LocalDate
    start_minute: StartMinute
    end_minute: EndMinute | None = None
    duration_minutes: DurationMinutes | None = Field(default=None, description="Elapsed length, instead of end_minute.")
    start_occurrence: StartOccurrence | None = None
    name: BlockName | None = None
    task_id: SavedId | None = None
    task_type_id: SavedId | None = None
    note: SupportingNote | None = None

    @model_validator(mode="after")
    def ordered(self):
        if (self.end_minute is None) == (self.duration_minutes is None):
            raise ValueError("Provide exactly one of end_minute or duration_minutes")
        if self.start_occurrence and self.duration_minutes is None:
            raise ValueError("start_occurrence needs duration_minutes")
        if self.end_minute is not None and self.end_minute <= self.start_minute:
            raise ValueError("end_minute must be after start_minute")
        return self


class MovePlannedOption(Strict):
    action: Literal["move_planned_block"]
    block_id: SavedId
    date: LocalDate | None = None
    start_minute: StartMinute | None = None

    @model_validator(mode="after")
    def destination(self):
        if self.date is None and self.start_minute is None:
            raise ValueError("Provide a destination date or start_minute")
        return self


class EditPlannedOption(Strict):
    action: Literal["edit_planned_block"]
    block_id: SavedId
    date: LocalDate | None = None
    start_minute: StartMinute | None = None
    end_minute: EndMinute | None = None
    name: BlockName | None = None
    task_id: SavedId | None = None
    task_type_id: SavedId | None = None
    note: SupportingNote | None = None
    append_note: SupportingNote | None = None

    @model_validator(mode="after")
    def validate_changes(self):
        changed = self.model_fields_set - {"action", "block_id"}
        if not changed:
            raise ValueError("Provide at least one changed field")
        if self.start_minute is not None and self.end_minute is not None and self.end_minute <= self.start_minute:
            raise ValueError("end_minute must be after start_minute")
        return self


class ResizePlannedOption(Strict):
    action: Literal["resize_planned_block"]
    block_id: SavedId
    delta_minutes: int = Field(strict=True, ge=-1440, le=1440)

    @model_validator(mode="after")
    def non_zero(self):
        if self.delta_minutes == 0:
            raise ValueError("delta_minutes must be non-zero")
        return self


class DeletePlannedOption(Strict):
    action: Literal["delete_planned_block"]
    block_id: SavedId


class BackfillActualOption(Strict):
    action: Literal["backfill_actual"]
    date: LocalDate
    start_minute: StartMinute
    end_minute: EndMinute
    task_type_paths: list[TypePath] = Field(min_length=1, max_length=4)
    name: BlockName | None = None
    note: SupportingNote | None = None
    task_id: SavedId | None = None
    planned_block_id: SavedId | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.end_minute <= self.start_minute:
            raise ValueError("end_minute must be after start_minute")
        return self


class TrackActualOption(Strict):
    action: Literal["track_actual"]
    task_type_paths: list[TypePath] = Field(min_length=1, max_length=4)
    name: BlockName | None = None
    task_id: SavedId | None = None
    planned_block_id: SavedId | None = None


class EditActualOption(Strict):
    action: Literal["edit_actual"]
    actual_block_id: SavedId
    start_minute: StartMinute | None = None
    end_minute: EndMinute | None = None
    name: BlockName | None = None
    note: SupportingNote | None = None
    note_mode: Literal["append", "replace"] = "replace"

    @model_validator(mode="after")
    def has_edit(self):
        if not (self.model_fields_set - {"action", "actual_block_id", "note_mode"}):
            raise ValueError("Provide at least one field to edit")
        if self.start_minute is not None and self.end_minute is not None and self.end_minute <= self.start_minute:
            raise ValueError("end_minute must be after start_minute")
        return self


class DeleteActualOption(Strict):
    action: Literal["delete_actual"]
    actual_block_id: SavedId


class KeepUnchangedOption(Strict):
    action: Literal["keep_unchanged"]


DayOptionCommand = Annotated[
    CreatePlannedOption
    | MovePlannedOption
    | EditPlannedOption
    | ResizePlannedOption
    | DeletePlannedOption
    | BackfillActualOption
    | TrackActualOption
    | EditActualOption
    | DeleteActualOption
    | KeepUnchangedOption,
    Field(discriminator="action"),
]


class ActionChoice(BaseModel, extra="forbid"):
    label: Label
    command: DayOptionCommand


class ActionDraftRange(DraftRange):
    task_id: SavedId | None = None
    task_type_id: SavedId | None = None
    note: SupportingNote | None = None


class MovePlannedTemplate(Strict):
    action: Literal["move_planned_block"]
    block_id: SavedId
    date: LocalDate | None = None
    start_minute: StartMinute | None = None


class CreatePlannedTemplate(Strict):
    action: Literal["create_planned_block"]
    date: LocalDate | None = None
    start_minute: StartMinute | None = None
    end_minute: EndMinute | None = None
    duration_minutes: DurationMinutes | None = None
    start_occurrence: StartOccurrence | None = None
    name: BlockName | None = None
    task_id: SavedId | None = None
    task_type_id: SavedId | None = None
    note: SupportingNote | None = None


class ResizePlannedTemplate(Strict):
    action: Literal["resize_planned_block"]
    block_id: SavedId
    change: Literal["total", "extend", "shorten"] = Field(
        default="total",
        description="What the answer means: the block's new total length, or how much to extend or shorten it by.",
    )


DayPickerTemplate = Annotated[
    MovePlannedTemplate | CreatePlannedTemplate | ResizePlannedTemplate,
    Field(discriminator="action"),
]


class DayActionQuestion(DayQuestion):
    draft: ActionDraftRange | None = None
    choices: list[ActionChoice] | None = Field(default=None, min_length=2, max_length=6)
    template: DayPickerTemplate | None = None

    @model_validator(mode="before")
    @classmethod
    def project_choice_options(cls, data):
        if isinstance(data, dict) and data.get("choices") and not data.get("options"):
            labels = [
                item["label"] for item in data["choices"] if isinstance(item, dict) and isinstance(item.get("label"), str)
            ]
            if labels:
                data = {**data, "options": labels}
        return data

    @model_validator(mode="after")
    def validate_bindings(self):
        if self.choices is not None:
            if self.kind != "single":
                raise ValueError("choices may only be used with kind='single'")
            if self.draft is not None or self.template is not None:
                raise ValueError("choices cannot be combined with draft or template")
            labels = [item.label for item in self.choices]
            if labels != self.options:
                raise ValueError("When using choices, omit options or match choice labels exactly")
            if all(item.command.action == "keep_unchanged" for item in self.choices):
                raise ValueError("At least one choice must perform an action")
        if self.template is not None:
            if self.kind not in ("time", "date", "duration"):
                raise ValueError("template may only be used with kind time, date or duration")
            if self.draft is not None or self.choices is not None:
                raise ValueError("template cannot be combined with draft or choices")
            self._validate_template()
        return self

    def _validate_template(self):
        tpl = self.template
        if self.kind == "time":
            if isinstance(tpl, MovePlannedTemplate):
                if tpl.start_minute is not None:
                    raise ValueError("Move template for kind='time' must omit start_minute")
            elif isinstance(tpl, CreatePlannedTemplate):
                if tpl.date is None or tpl.duration_minutes is None or tpl.start_minute is not None or tpl.end_minute is not None:
                    raise ValueError("Create template for kind='time' needs date and duration_minutes only")
            else:
                raise ValueError("kind='time' supports move_planned_block or create_planned_block templates")
        elif self.kind == "date":
            if isinstance(tpl, MovePlannedTemplate):
                if tpl.date is not None:
                    raise ValueError("Move template for kind='date' must omit date")
            elif isinstance(tpl, CreatePlannedTemplate):
                if (tpl.date is not None or tpl.start_minute is None or tpl.end_minute is None
                        or tpl.end_minute <= tpl.start_minute or tpl.start_occurrence is not None):
                    raise ValueError("Create template for kind='date' needs start_minute < end_minute and no date")
            else:
                raise ValueError("kind='date' supports move_planned_block or create_planned_block templates")
        elif self.kind == "duration":
            if isinstance(tpl, CreatePlannedTemplate):
                if tpl.date is None or tpl.start_minute is None or tpl.end_minute is not None or tpl.duration_minutes is not None:
                    raise ValueError("Create template for kind='duration' needs date and start_minute only")
            elif not isinstance(tpl, ResizePlannedTemplate):
                raise ValueError("kind='duration' supports create_planned_block or resize_planned_block templates")


OPTION_ACTIONS_PROMPT = """
When the user ALREADY asked to create, move, edit, log or delete a Day block and only one decision
or parameter remains, bind the typed action directly to ask_user so tapping executes immediately:
- For single-choice disambiguation or conflict slots, use kind="single" with `choices: [{label, command}, ...]`
  (omit `options`). Include verified free slots or exact candidate targets, and optionally a `keep_unchanged`
  choice when appropriate. Every command is server-validated before the question is shown.
- For a new Planned Block missing start/end time, use kind="time_range" with `draft` (preserving `task_id`,
  `task_type_id` and `note` when scheduling a Task or classified block).
- For an existing Planned Block missing just a start time, date or duration (when not using time_range),
  use kind="time", "date" or "duration" with `template`.
- A duration answer to a resize_planned_block template sets the block's total length. Ask "How long should it last
  in total?". To ask how much longer or shorter instead, set `change` to "extend" or "shorten" and say so in the prompt.
- duration_minutes counts elapsed time across clock changes. If a start time occurs twice because the clocks go
  back, ask which one with `choices` that set duration_minutes and `start_occurrence`.
NEVER attach `choices`, `draft` or `template` to advisory, read-only, preference or "don't change anything"
questions — use plain `options` (without `choices`/`template`) when the user did not ask to save a change.
"""


PLAN_ACTIONS = {
    "create_planned_block",
    "move_planned_block",
    "edit_planned_block",
    "resize_planned_block",
    "delete_planned_block",
}


def _plan_command(cmd: BaseModel) -> dict:
    raw = cmd.model_dump(mode="json", exclude_unset=True)
    if raw["action"] == "resize_planned_block":
        return {"action": "edit_planned_block", "block_id": raw["block_id"], "delta_minutes": raw["delta_minutes"]}
    if raw["action"] == "move_planned_block":
        raw = {k: v for k, v in raw.items() if v is not None}
    return raw


def _tracking_args(cmd: BaseModel):
    action = cmd.action
    if action == "backfill_actual":
        sh, sm = divmod(cmd.start_minute, 60)
        eh, em = divmod(cmd.end_minute % 1440, 60)
        args = dict(
            action="backfill",
            date=cmd.date.isoformat(),
            hour=sh,
            minute=sm,
            end_hour=eh,
            end_minute=em,
            task_type_paths=list(cmd.task_type_paths),
            block_name=cmd.name,
            note=cmd.note,
            task_id=cmd.task_id,
            planned_block_id=cmd.planned_block_id,
        )
        return "propose_tracking", {k: v for k, v in args.items() if v is not None}
    if action == "track_actual":
        args = dict(
            action="track",
            task_type_paths=list(cmd.task_type_paths),
            block_name=cmd.name,
            task_id=cmd.task_id,
            planned_block_id=cmd.planned_block_id,
        )
        return "propose_tracking", {k: v for k, v in args.items() if v is not None}
    if action == "edit_actual":
        args = dict(action="edit", actual_block_id=cmd.actual_block_id)
        if cmd.start_minute is not None:
            args["start_hour"], args["start_minute"] = divmod(cmd.start_minute, 60)
        if cmd.end_minute is not None:
            # Midnight at the end of the day is 00:00, the first one after the start.
            args["end_hour"], args["end_minute"] = divmod(cmd.end_minute % 1440, 60)
        if cmd.name is not None:
            args["block_name"] = cmd.name
        if cmd.note is not None:
            args["note"] = cmd.note
            args["note_mode"] = cmd.note_mode
        return "propose_actual_block_change", args
    if action == "delete_actual":
        return "propose_actual_block_change", dict(action="delete", actual_block_id=cmd.actual_block_id)
    raise ValueError(f"Unsupported tracking action: {action}")


def _explicit_clock(args: dict) -> dict:
    """Option hours are always 24-hour. Without a meridiem, tracking reads 9 as either 09:00 or 21:00."""
    exact = dict(args)
    for prefix in ("", "start_", "end_"):
        hour = args.get(f"{prefix}hour")
        if hour is not None:
            exact[f"{prefix}hour"] = hour % 12 or 12
            exact[f"{prefix}meridiem"] = "pm" if hour >= 12 else "am"
    return exact


def build_tracking_proposal(entry: dict, sent_at: dt.datetime, tracking_ctx: dict | None, db=None) -> dict:
    if not tracking_ctx:
        raise ValueError("Tracking context unavailable for recording option.")
    if entry["tool"] == "propose_tracking":
        args = tracking_v2.ProposeTrackingV2Args.model_validate(_explicit_clock(entry["args"]))
        built = tracking_v2.propose(args, sent_at, tracking_ctx, db)
    else:
        args = tracking_v2.BoundaryChangeArgs.model_validate(_explicit_clock(entry["args"]))
        built = tracking_v2.propose_change(args, sent_at, tracking_ctx, db)
    if "error" in built:
        raise ValueError(built["error"])
    return built["proposal"]


def _dry_run_command(db, entry: dict, now: dt.datetime, sent_at: dt.datetime, tracking_ctx: dict | None):
    kind = entry["kind"]
    if kind == "keep_unchanged":
        return
    if kind == "plan":
        assistant_changes.prepare(db, entry["command"], now, apply=False)
        return
    if kind == "tracking":
        build_tracking_proposal(entry, sent_at, tracking_ctx, db)
        return
    raise ValueError(f"Unknown bound action kind: {kind}")


def _encode_command(cmd: BaseModel) -> dict:
    if cmd.action == "keep_unchanged":
        return {"kind": "keep_unchanged"}
    if cmd.action in PLAN_ACTIONS:
        return {"kind": "plan", "command": _plan_command(cmd)}
    tool, args = _tracking_args(cmd)
    return {"kind": "tracking", "tool": tool, "args": args}


def _validate_draft_links(db, draft: ActionDraftRange | CreatePlannedTemplate):
    if draft.task_id is not None:
        day_service._active_task(db, draft.task_id, allow_completed=False)
    if draft.task_type_id is not None:
        task_type = db.get(TaskType, draft.task_type_id)
        if task_type is None or task_type.is_merged:
            raise ValueError("Choose an existing, non-merged Task Type.")


class BoundQuestion(NamedTuple):
    public_payload: dict[str, Any]
    private_bindings: dict[str, Any] | None


def validate_and_bind(
    question: DayActionQuestion, sent_at: dt.datetime, tracking_ctx: dict | None,
    *, block_guards: dict[int, str | None] | None = None,
) -> BoundQuestion:
    now = utc_now()
    public = {
        "prompt": question.prompt,
        "kind": question.kind,
        "options": list(question.options),
        "recommended": question.recommended,
    }
    bindings = None
    with assistant_session(get_engine()) as db:
        if question.choices is not None:
            mapped = {}
            for choice in question.choices:
                entry = _encode_command(choice.command)
                try:
                    _dry_run_command(db, entry, now, sent_at, tracking_ctx)
                except ValueError as error:
                    raise ValueError(f"Invalid choice '{choice.label}': {error}") from error
                command = choice.command
                if isinstance(command, EditActualOption):
                    entry["block_guard"] = (block_guards or {}).get(command.actual_block_id)
                elif isinstance(command, DeletePlannedOption) or (
                    isinstance(command, EditPlannedOption) and "note" in command.model_fields_set
                ):
                    entry["block_guard"] = (block_guards or {}).get(command.block_id)
                mapped[choice.label] = entry
            bindings = {"mode": "choices", "choices": mapped}
        elif question.draft is not None:
            draft_public = {
                "name": question.draft.name,
                "date": question.draft.date.isoformat(),
                "start_minute": question.draft.start_minute,
                "end_minute": question.draft.end_minute,
            }
            public["draft"] = draft_public
            try:
                _validate_draft_links(db, question.draft)
            except ValueError as error:
                raise ValueError(f"Invalid time_range draft: {error}") from error
            raw = question.draft.model_dump(mode="json", exclude_unset=True)
            extra = {k: raw[k] for k in ("task_id", "task_type_id", "note") if k in raw}
            bindings = {"mode": "time_range", "draft": draft_public, "extra": extra}
        elif question.template is not None:
            tpl = question.template
            if isinstance(tpl, (MovePlannedTemplate, ResizePlannedTemplate)):
                assistant_plan_changes.get_block(db, tpl.block_id)
            elif isinstance(tpl, CreatePlannedTemplate):
                _validate_draft_links(db, tpl)
            bindings = {
                "mode": "template",
                "kind": question.kind,
                "template": tpl.model_dump(mode="json", exclude_unset=True),
            }
    if bindings is not None:
        public["direct_actions"] = True
    return BoundQuestion(public_payload=public, private_bindings=bindings)


_TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})(?::00)?\s*$")
_DATE_RE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})\s*$")
_DURATION_MIN_RE = re.compile(r"^\s*(\d{1,4})\s*(?:min|mins|minute|minutes|m)\s*$", re.I)
_DURATION_HR_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:hr|hrs|hour|hours|h)\s*$", re.I)


def _parse_time_minutes(text: str) -> int | None:
    match = _TIME_RE.match(text)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour * 60 + minute
    return None


def _parse_duration_minutes(text: str) -> int | None:
    if match := _DURATION_MIN_RE.match(text):
        val = int(match.group(1))
        return val if 1 <= val <= 1440 else None
    if match := _DURATION_HR_RE.match(text):
        val = round(float(match.group(1)) * 60)
        return val if 1 <= val <= 1440 else None
    return None


def find_matching_bound_action(bindings: dict | None, message: str, selected_range: DraftRange | None) -> dict | None:
    if not bindings:
        return None
    mode = bindings.get("mode")
    if mode == "choices":
        choices = bindings.get("choices") or {}
        if message in choices:
            return choices[message]
        folded = message.strip().casefold()
        for label, entry in choices.items():
            if label.strip().casefold() == folded:
                return entry
        return None
    if mode == "time_range":
        if selected_range is None:
            return None
        draft = bindings["draft"]
        if selected_range.name != draft["name"] or selected_range.date.isoformat() != draft["date"]:
            return None
        command = {
            "action": "create_planned_block",
            "name": selected_range.name,
            "date": selected_range.date.isoformat(),
            "start_minute": selected_range.start_minute,
            "end_minute": selected_range.end_minute,
            **(bindings.get("extra") or {}),
        }
        return {"kind": "plan", "command": command}
    if mode == "template":
        kind = bindings.get("kind")
        tpl = dict(bindings.get("template") or {})
        action = tpl.get("action")
        if kind == "time":
            start = _parse_time_minutes(message)
            if start is None:
                return None
            if action == "move_planned_block":
                cmd = {k: v for k, v in tpl.items() if v is not None}
                cmd["start_minute"] = start
                return {"kind": "plan", "command": cmd}
            if action == "create_planned_block":
                if not tpl.get("duration_minutes"):
                    return None
                tpl["start_minute"] = start
                return {"kind": "plan", "command": tpl}
        if kind == "date":
            match = _DATE_RE.match(message)
            if not match:
                return None
            try:
                chosen = dt.date.fromisoformat(match.group(1)).isoformat()
            except ValueError:
                return None
            tpl["date"] = chosen
            if action == "move_planned_block":
                tpl = {k: v for k, v in tpl.items() if v is not None}
            return {"kind": "plan", "command": tpl}
        if kind == "duration":
            minutes = _parse_duration_minutes(message)
            if minutes is None:
                return None
            if action == "create_planned_block":
                if tpl.get("start_minute") is None:
                    return None
                tpl["duration_minutes"] = minutes
                return {"kind": "plan", "command": tpl}
            if action == "resize_planned_block":
                change = tpl.get("change", "total")
                length = (
                    {"duration_minutes": minutes} if change == "total"
                    else {"delta_minutes": minutes if change == "extend" else -minutes}
                )
                return {"kind": "plan", "command": {"action": "edit_planned_block", "block_id": tpl["block_id"], **length}}
    return None


def bound_action_validation_error(entry: dict, sent_at: dt.datetime, tracking_ctx: dict | None) -> str | None:
    try:
        with assistant_session(get_engine()) as db:
            _dry_run_command(db, entry, utc_now(), sent_at, tracking_ctx)
        return None
    except ValueError as error:
        return str(error)
