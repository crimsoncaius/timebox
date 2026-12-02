"""Server-owned plan snapshots and the bounded model presentation grammar."""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.assistant_calendar import CalendarSnapshot, Provenance
from app.services.assistant_limits import MAX_CARDS


class PlannedRow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    start_minute: int = Field(ge=0, lt=1440)
    end_minute: int = Field(gt=0, le=1440)
    name: str | None
    task_type: str
    task_id: int | None
    task_title: str | None

    @model_validator(mode="after")
    def ordered(self):
        if self.end_minute <= self.start_minute:
            raise ValueError("Invalid block times")
        return self


class PlanSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: int = Field(default=1, ge=1, le=1)
    snapshot_id: str
    date: str
    reporting_timezone: str
    read_at: str
    planned_blocks: list[PlannedRow]

    @field_validator("date")
    @classmethod
    def date_valid(cls, value):
        dt.date.fromisoformat(value)
        return value

    @field_validator("reporting_timezone")
    @classmethod
    def zone_valid(cls, value):
        ZoneInfo(value)
        return value

    @field_validator("read_at")
    @classmethod
    def instant_valid(cls, value):
        if dt.datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() != dt.timedelta(0):
            raise ValueError("Read time must be UTC")
        return value


class BlockRow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: int
    lane: Literal["planned", "actual"]
    start_at: str
    end_at: str
    running: bool
    duration_minutes: int = Field(ge=0)
    minutes_in_date: int = Field(ge=0)
    name: str | None
    task_type: str
    task_id: int | None
    task_title: str | None
    planned_block_id: int | None
    google_calendar: Provenance | None = Field(default=None, exclude_if=lambda value: value is None)
    supporting_note: str | None = Field(default=None, max_length=2000)
    task_description: str | None = Field(default=None, max_length=2000)


class BlockSnapshot(PlanSnapshot):
    schema_version: Literal[2] = 2
    planned_blocks: list[PlannedRow] = Field(default_factory=list, exclude=True)
    group_by: Literal["blocks"]
    lane: Literal["planned", "actual", "both"]
    task_type: str | None
    blocks: list[BlockRow]
    recurring_not_materialized: bool
    actual_unavailable_reason: str | None


class TaskTypeRow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task_type: str
    period: str
    planned_seconds: float | None = Field(default=None, ge=0)
    actual_seconds: float | None = Field(default=None, ge=0)
    difference_seconds: float | None = None


class TaskTypeSnapshot(PlanSnapshot):
    schema_version: Literal[3] = 3
    planned_blocks: list[PlannedRow] = Field(default_factory=list, exclude=True)
    group_by: Literal["task_type"]
    lane: Literal["planned", "actual", "both"]
    task_type: str | None
    start: str
    end: str
    detail: Literal["total", "day", "week"]
    weekdays: list[int] | None
    types: list[TaskTypeRow]
    recurring_not_materialized: bool


def validate_snapshot(value: dict) -> dict:
    if value.get("schema_version") == 4:
        from app.services.assistant_tasks import validate
        return validate(value)
    if value.get("schema_version") == 5:
        return CalendarSnapshot.model_validate(value).model_dump()
    model = {1: PlanSnapshot, 2: BlockSnapshot, 3: TaskTypeSnapshot}.get(value.get("schema_version", 1))
    if model is None:
        raise ValueError("Unknown snapshot schema version")
    return model.model_validate(value).model_dump(exclude_none=False)


def snapshot(plan: dict) -> dict:
    return validate_snapshot({"read_at": dt.datetime.now(dt.UTC).isoformat(),
        "schema_version": 1, **plan, "snapshot_id": str(uuid4())})


def text_schedule(plan: dict) -> str:
    if plan.get("schema_version") == 3:
        lines = [f"Time by Task Type for {plan['start']}–{plan['end']} · As of {plan['read_at']} · {plan['reporting_timezone']}"]
        for row in plan["types"]:
            values = [f"{label}: {row[key]/60:g} min" for key, label in
                      (("planned_seconds", "Planned"), ("actual_seconds", "Actual"), ("difference_seconds", "Actual minus planned"))
                      if row.get(key) is not None]
            lines.append(f"{row['task_type']} · {row['period']} · " + " · ".join(values))
        if not plan["types"]:
            lines.append("No stored time for this selection.")
        if plan["recurring_not_materialized"]:
            lines.append("Future recurring work is not materialized; actual time stops at the read time.")
        return "\n".join(lines) + "\n\n"
    if plan.get("schema_version") == 2:
        lines = [f"Blocks for {plan['date']} · As of {plan['read_at']} · {plan['reporting_timezone']}"]
        for row in plan["blocks"]:
            title = row["name"] or row["task_title"] or row["task_type"]
            lines.append(f"{row['lane'].title()} · {row['start_at']}–{row['end_at']} · {title} · {row['task_type']} · {row['duration_minutes']} min ({row['minutes_in_date']} min in date)")
        if not plan["blocks"]:
            lines.append("No stored Blocks for this selection.")
        if plan["recurring_not_materialized"]:
            lines.append("Recurring work is not materialized for this future date.")
        if plan["actual_unavailable_reason"]:
            lines.append(plan["actual_unavailable_reason"])
        return "\n".join(lines) + "\n\n"
    def clock(minute):
        return f"{minute // 60:02}:{minute % 60:02}"
    read = dt.datetime.fromisoformat(plan["read_at"].replace("Z", "+00:00")).astimezone(ZoneInfo(plan["reporting_timezone"]))
    lines = [f"Plan for {plan['date']} · Read at {read:%H:%M} · {plan['reporting_timezone']}"]
    for row in plan["planned_blocks"]:
        title = row["name"] or row["task_title"] or row["task_type"]
        lines.append(f"{clock(row['start_minute'])}–{clock(row['end_minute'])} · {title} · {row['task_type']}")
    if not plan["planned_blocks"]:
        lines.append("No Planned Blocks for this date.")
    return "\n".join(lines) + "\n\n"


# Reads retained for textual answers only; selecting them shows no card.
TEXT_ONLY_KINDS = {
    "google_calendar": "Google Calendar status is text only",
    "series": "Recurring Task Series reads are available for textual answers only",
}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate presentation field")
        result[key] = value
    return result


CONTROL_PREFIXES = ('{"presentation"', '{"snapshot_id"', '{"snapshot_ids"')
MAX_HEADER_BYTES = 512
# Explicit requests to see the schedule or saved Tasks. Used only to recover an
# omitted selector when exactly one displayable read happened in this response.
CARD_REQUEST = re.compile(
    r"\b(?:show|display|see|view|pull up|bring up|give me|list)\b[^.?!\n]{0,40}"
    r"\b(?:plan|plans|schedule|day|agenda|blocks?|timeline|calendar|tasks?)\b", re.IGNORECASE)


def wants_card(request: str | None) -> bool:
    return bool(request and CARD_REQUEST.search(request))


def _compact(text: str) -> str:
    return re.sub(r"\s", "", text)


class PresentationParser:
    """Consumes the optional leading selector and streams answer text.

    Malformed, unknown or misplaced selectors never interrupt a response: the
    control syntax is withheld from the answer, valid references are kept, and
    `issues` records what was dropped for tracing.
    """

    def __init__(self, snapshots: dict[str, dict], *, can_reset: bool = False):
        self.snapshots = snapshots
        self.buffer = ""
        self.selected = False
        self.text_only = False
        self.allow_empty = False
        self.pending_body = ""
        # True when the client accepts answer_reset, so a late selector can be
        # moved ahead of text that has already been emitted.
        self.can_reset = can_reset
        self.emitted = ""
        self.carded = False
        # Returns snapshot IDs to show when a card was requested but no valid
        # selector was supplied. None disables recovery.
        self.fallback_cards = None
        self.issues: list[str] = []
        self.discarding = False

    def expect_text_only(self):
        """After a Tracking Proposal the answer is plain text; a leading none-selector is tolerated and removed."""
        self.text_only = True

    # Control objects -------------------------------------------------------

    @staticmethod
    def _control_kind(text: str, position: int):
        suffix = _compact(text[position:position + 4 * MAX_HEADER_BYTES])
        if any(suffix.startswith(prefix) for prefix in CONTROL_PREFIXES):
            return "control"
        if any(prefix.startswith(suffix) for prefix in CONTROL_PREFIXES):
            return "partial"
        return None

    def _object(self, text: str, position: int, final: bool):
        """Return (value, end) for a complete object, (None, end) for malformed syntax, or None to wait."""
        try:
            value, end = json.JSONDecoder().raw_decode(text, position)
        except ValueError:
            if not final and len(text[position:].encode("utf-8")) <= MAX_HEADER_BYTES:
                return None
            self.issues.append("malformed presentation selector")
            ends = [i + 1 for i in (text.find("}", position),) if i >= 0]
            ends += [i for i in (text.find("\n", position),) if i >= 0]
            if not ends and not final:
                # Keep withholding the rest of this control line as it streams.
                self.discarding = True
            return None, min(ends) if ends else len(text)
        try:
            json.loads(text[position:end], object_pairs_hook=unique_object)
        except ValueError:
            self.issues.append("duplicate presentation field")
            return None, end
        return value, end

    def _selection(self, value) -> tuple[list[str], bool]:
        """Return the valid snapshot IDs and whether the object explicitly selected no cards."""
        if not isinstance(value, dict):
            self.issues.append("invalid presentation selector")
            return [], False
        kind = value.get("presentation")
        if value == {"presentation": "none"}:
            return [], True
        if kind not in ("snapshot", "snapshots") or set(value) - {"presentation", "snapshot_id", "snapshot_ids"}:
            self.issues.append("invalid presentation selector")
        keys = [value["snapshot_id"]] if isinstance(value.get("snapshot_id"), str) else []
        if isinstance(value.get("snapshot_ids"), list):
            keys += value["snapshot_ids"]
        if not keys:
            self.issues.append("no snapshot selected")
        valid = []
        for key in keys:
            if not isinstance(key, str) or key not in self.snapshots or key in valid:
                self.issues.append("unknown or duplicate snapshot selection")
            elif self.snapshots[key].get("kind") == "choices":
                self.issues.append("choices are not Task Cards")
            elif self.snapshots[key].get("kind") in TEXT_ONLY_KINDS:
                self.issues.append(TEXT_ONLY_KINDS[self.snapshots[key]["kind"]])
            else:
                valid.append(key)
        if len(valid) > MAX_CARDS:
            self.issues.append("too many cards selected")
            valid = valid[:MAX_CARDS]
        return valid, kind == "none"

    def cards(self, keys):
        if any(self.snapshots[key].get("kind") == "choices" for key in keys):
            raise ValueError("Choices are not Task Cards")
        events = []
        for key in keys:
            if self.snapshots[key].get("kind") in TEXT_ONLY_KINDS:
                self.issues.append(TEXT_ONLY_KINDS[self.snapshots[key]["kind"]])
                continue
            try:
                value = validate_snapshot(self.snapshots[key])
            except (ValueError, KeyError):
                self.issues.append("invalid snapshot")
                continue
            events.append(("task_card" if value.get("kind") == "tasks" else "plan_card", value))
        self.carded = self.carded or bool(events)
        return events

    def _fallback(self):
        if self.carded or self.text_only or self.fallback_cards is None:
            return []
        keys = [key for key in self.fallback_cards() if key in self.snapshots]
        events = self.cards(keys[:MAX_CARDS])
        if events:
            self.issues.append("omitted selector recovered")
        return events

    # Streaming -------------------------------------------------------------

    def body(self, text: str, *, final=False):
        """Stream prose, withholding control objects and relocating a late selector when possible."""
        text = self.pending_body + text
        self.pending_body = ""
        if self.discarding:
            line_end = text.find("\n")
            if line_end < 0:
                return []
            self.discarding, text = False, text[line_end + 1:]
        events, out, start = [], "", 0
        position = text.find("{")
        while position >= 0:
            kind = self._control_kind(text, position)
            if kind == "partial":
                out += text[start:position]
                if final:
                    if len(_compact(text[position:])) > 1:
                        self.issues.append("incomplete presentation selector")
                        start = len(text)
                    else:
                        start = position
                else:
                    self.pending_body, start = text[position:], len(text)
                break
            if kind == "control":
                parsed = self._object(text, position, final)
                out += text[start:position]
                if parsed is None:
                    self.pending_body, start = text[position:], len(text)
                    break
                value, end = parsed
                keys = self._selection(value)[0] if value is not None else []
                if keys and not self.carded and not self.emitted:
                    # Nothing has been emitted yet, so the cards can still lead.
                    events.extend(self.cards(keys))
                elif keys and not self.carded and self.can_reset:
                    cards = self.cards(keys)
                    if cards:
                        events.append(("answer_reset", {}))
                        events.extend(cards)
                        out, self.emitted = self.emitted + out, ""
                elif value is not None:
                    self.issues.append("late presentation selector ignored")
                start = end
                position = text.find("{", start)
                continue
            position = text.find("{", position + 1)
        out += text[start:]
        if out:
            self.emitted += out
            events.append(("text_delta", {"text": out}))
        return events

    def _start_text(self, text, *, final=False):
        self.selected, self.buffer = True, ""
        return self._fallback() + self.body(text, final=final)

    def _header(self, final: bool):
        position = len(self.buffer) - len(self.buffer.lstrip())
        parsed = self._object(self.buffer, position, final)
        if parsed is None:
            return []
        value, end = parsed
        keys, explicit_none = self._selection(value) if value is not None else ([], False)
        rest = re.sub(r"^[ \t]*(?:\r?\n|\\n)", "", self.buffer[end:], count=1)
        self.selected, self.buffer = True, ""
        events = self.cards(keys)
        if not events and not explicit_none:
            events = self._fallback()
        return events + self.body(rest, final=final)

    def feed(self, text: str) -> list[tuple[str, dict]]:
        if self.selected:
            return self.body(text)
        self.buffer += text
        stripped = self.buffer.lstrip()
        if not stripped:
            return []
        position = len(self.buffer) - len(stripped)
        kind = self._control_kind(self.buffer, position) if stripped.startswith("{") else None
        if kind is None:
            # Ordinary prose, including an answer that happens to begin with a brace.
            return self._start_text(self.buffer)
        if kind == "partial":
            return []
        try:
            _, end = json.JSONDecoder().raw_decode(self.buffer, position)
        except ValueError:
            return self._header(False)
        # A complete selector alone may be a card-only answer: wait for the
        # confirmed terminal (finish) or for the answer text that follows.
        rest = self.buffer[end:]
        return [] if "\n" not in rest and not rest.strip() else self._header(False)

    def finish(self, *, successful_terminal: bool = False) -> list[tuple[str, dict]]:
        if self.selected:
            return self.body("", final=True)
        if not self.buffer.strip():
            self.selected = True
            return self._fallback() if successful_terminal else []
        # Only a confirmed normal model terminal may delimit a card-only selector.
        # EOF, cancellation, truncation, or a closing brace during streaming cannot.
        if not successful_terminal:
            raise ValueError("Incomplete presentation header")
        stripped = self.buffer.lstrip()
        kind = self._control_kind(self.buffer, len(self.buffer) - len(stripped))
        if kind == "partial" and len(_compact(stripped)) > 1:
            self.issues.append("incomplete presentation selector")
            self.selected, self.buffer = True, ""
            return self._fallback()
        if kind != "control":
            return self._start_text(self.buffer, final=True)
        return self._header(True)


def selector_report(raw: str, snapshots: dict[str, dict]) -> tuple[list[str], list[str]]:
    """Strict evaluation reading of one raw final answer: (model-selected snapshot IDs, selector issues).

    Runtime degradation keeps a response usable; evaluation still gives no
    credit for selectors the model got wrong or cards the server recovered.
    """
    parser = PresentationParser(snapshots)
    events = parser.feed(raw) + parser.finish(successful_terminal=True)
    return [data["snapshot_id"] for kind, data in events if kind in ("plan_card", "task_card")], parser.issues
