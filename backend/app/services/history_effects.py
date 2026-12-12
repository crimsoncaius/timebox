"""Collect the user-facing net effects of planner ORM writes in one transaction."""

from __future__ import annotations

import datetime as dt
from calendar import day_abbr
from dataclasses import dataclass, field
from enum import Enum

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import as_utc, get_zone
from app.db.base import Base
from app.models.activity import ActivityState
from app.models.battle_plan import (
    Project,
    RecurringChecklistItem,
    RecurringPlannedBlockRealization,
    RecurringPreplanningSlot,
    RecurringTemplate,
    Task,
)
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.models.time_goal import TimeGoal, TimeGoalTarget
from app.services.recurrence.common import _json_list
from app.services.task_type_service import UNSPECIFIED_TASK_TYPE


def _lookup(source, reference, target, value, *, by="id"):
    related = target.__table__.alias()
    return select(related.c[value]).where(related.c[by] == source.__table__.c[reference]).scalar_subquery()


def _read(model, columns, **labels):
    table = model.__table__
    return select(table.c.id, *(table.c[key] for key in columns.split()),
                  *(expression.label(name) for name, expression in labels.items()))


_ZONE = select(ActivityState.reporting_timezone).where(ActivityState.id == 1).scalar_subquery()
_PLAN = TimeBlock.__table__.alias()
_PLAN_DATE = (select(Day.date).join_from(_PLAN, Day.__table__, _PLAN.c.day_id == Day.id)
              .where(_PLAN.c.id == TimeBlock.planned_block_id).scalar_subquery())
_SERIES_FIELDS = {"Title": "title", "Status": "status", "Mode": "mode", "Frequency": "frequency",
                  "Interval": "interval", "Day of month": "month_day", "Sessions per period": "quota_count",
                  "Start date": "start_date", "End date": "end_date", "Cycle limit": "cycle_limit",
                  "Keep unfinished overdue": "keep_unfinished_overdue", "Track as Habit": "track_as_habit",
                  "Urgency": "urgency", "Importance": "importance"}
_READERS = {
    Project: _read(Project, "name position"),
    TaskType: _read(TaskType, "name is_merged merged_into_id",
                    merged_into=_lookup(TaskType, "merged_into_id", TaskType, "name")),
    RecurringTemplate: _read(
        RecurringTemplate, " ".join(_SERIES_FIELDS.values()) + " weekdays_json preplanning_mode task_type_id position description",
        task_type=_lookup(RecurringTemplate, "task_type_id", TaskType, "name"),
    ),
    RecurringChecklistItem: _read(
        RecurringChecklistItem, "title position track_as_habit",
        series=_lookup(RecurringChecklistItem, "template_id", RecurringTemplate, "title"),
    ),
    RecurringPreplanningSlot: _read(
        RecurringPreplanningSlot, "position weekday start_minute end_minute removed_at",
        series=_lookup(RecurringPreplanningSlot, "template_id", RecurringTemplate, "title"),
    ),
    Task: _read(
        Task, "title parent_id project_id task_type_id recurrence_kind occurrence_key recurrence_overrides_json "
        "status checked completed_at completion_local_date ready_to_plan is_blocked urgency importance "
        "deadline_date deadline_at reminder_at position archived_at deleted_at session_index description blocking_reason",
        parent=_lookup(Task, "parent_id", Task, "title"),
        required_sessions=_lookup(Task, "parent_id", Task, "expected_sessions"),
        project=_lookup(Task, "project_id", Project, "name"),
        task_type=_lookup(Task, "task_type_id", TaskType, "name"),
        series=_lookup(Task, "recurring_template_id", RecurringTemplate, "title"),
        series_habit=_lookup(Task, "recurring_template_id", RecurringTemplate, "track_as_habit"),
        item_habit=_lookup(Task, "checklist_item_id", RecurringChecklistItem, "track_as_habit"),
        zone=_ZONE,
    ),
    TimeBlock: _read(
        TimeBlock, "lane name task_id task_type_id planned_block_id start_at end_at start_minute end_minute note",
        task=_lookup(TimeBlock, "task_id", Task, "title"),
        task_type=_lookup(TimeBlock, "task_type_id", TaskType, "name"),
        date=_lookup(TimeBlock, "day_id", Day, "date"),
        zone=_ZONE,
        generated=_lookup(TimeBlock, "id", RecurringPlannedBlockRealization, "state", by="planned_block_id"),
        planned_name=_lookup(TimeBlock, "planned_block_id", TimeBlock, "name"),
        planned_start=_lookup(TimeBlock, "planned_block_id", TimeBlock, "start_at"),
        planned_minute=_lookup(TimeBlock, "planned_block_id", TimeBlock, "start_minute"),
        planned_task_id=_lookup(TimeBlock, "planned_block_id", TimeBlock, "task_id"),
        planned_date=_PLAN_DATE,
    ),
    TimeGoal: _read(TimeGoal, "task_type_id unit interval start_date end_date",
                    task_type=_lookup(TimeGoal, "task_type_id", TaskType, "name")),
    ActivityState: _read(ActivityState, "reporting_timezone"),
    RecurringPlannedBlockRealization: _read(RecurringPlannedBlockRealization, "planned_block_id state"),
}

_Key = tuple[type[Base], int]
_Scalar = str | int | bool | dt.date | dt.datetime | None
_Targets = tuple[tuple[dt.date, int], ...]
_Row = dict[str, _Scalar | _Targets]


@dataclass(frozen=True)
class _Fact:
    value: _Scalar | tuple[_Scalar, ...]
    text: str | None = field(default=None, compare=False)

    def display(self) -> str:
        if self.text is not None:
            return self.text
        if isinstance(self.value, bool):
            return "Yes" if self.value else "No"
        if isinstance(self.value, Enum):
            return self.value.value.replace("_", " ").capitalize()
        return str(self.value)


@dataclass(frozen=True)
class _Item:
    subject: str
    facts: dict[str, _Fact]
    highlights: tuple[str, ...] = ()
    task_ids: tuple[int | None, ...] = ()
    habit: bool = False


def _quote(value: str) -> str:
    return f'“{" ".join(value.split())}”'


def _name(kind: str, value: str | None) -> str:
    return f"{kind} {_quote(value)}" if value else kind


def _name_fact(value: str | None) -> _Fact:
    return _Fact(value, _quote(value) if value else None)


def _link(row: _Row, key: str) -> _Fact:
    value = row[f"{key}_id"]
    name = row[key]
    return _Fact(value, _quote(name) if name else "Unknown")


def _position(value: int) -> _Fact:
    return _Fact(value, str(value + 1))


def _instant(value: dt.datetime, zone: str) -> str:
    local = as_utc(value).astimezone(get_zone(zone))
    precision = "seconds" if local.second or local.microsecond else "minutes"
    return f"{local.date()} {local.time().isoformat(timespec=precision)} {local.tzname()}"


def _date_time(value: dt.date | dt.datetime | None, zone: str) -> _Fact:
    if isinstance(value, dt.datetime):
        return _Fact(as_utc(value), _instant(value, zone))
    return _Fact(value)


def _minute(value: int) -> str:
    hours, minutes = divmod(value, 60)
    return f"{hours:02}:{minutes:02}"


def _grid(start: int | None, end: int | None, date: dt.date | None = None) -> _Fact:
    if start is None or end is None:
        return _Fact(None)
    day = f"{date} " if date else ""
    return _Fact((date, start, end), f"{day}{_minute(start)} to {_minute(end)}")


def _task(row: _Row, other: _Row, task_id: int, zone: str) -> _Item:
    kind = row["recurrence_kind"]
    subtask = row["parent_id"] is not None and kind != "quota_session"
    habit = row["item_habit"] if subtask else row["series_habit"]
    subject = _name("Subtask" if subtask else "Task", row["title"])
    if kind == "quota_session":
        subject = f'{_name("Habit session" if habit else "Session", row["series"] or row["parent"])} ({row["title"]})'
    elif habit:
        subject = _name("Habit" if not subtask else "Checklist Item Habit", row["title"])
    elif subtask and row["parent"]:
        subject += f' in {_quote(row["parent"])}'
    if row["occurrence_key"]:
        date = row["occurrence_key"].partition(":")[2]
        try:
            subject += f" ({dt.date.fromisoformat(date)})"
        except ValueError:
            pass

    facts = {"Title": _name_fact(row["title"]), "Archived": _Fact(bool(row["archived_at"])),
             "In Trash": _Fact(bool(row["deleted_at"]))}
    if subtask:
        facts["Checked"] = _Fact(row["checked"])
        facts["Parent Task"] = _link(row, "parent")
    else:
        completion = row["completion_local_date"] or row["completed_at"]
        status = row["status"]
        if habit and kind == "quota_session" and (row["session_index"] or 0) > (row["required_sessions"] or 0):
            facts.pop("In Trash")
            if row["deleted_at"]:
                status, completion = "open", None
        if habit and isinstance(completion, dt.datetime):
            completion = as_utc(completion).astimezone(get_zone(zone)).date()
        facts.update({
            "Status": _Fact(status), "Completion": _date_time(completion, zone),
            "Ready to Plan": _Fact(row["ready_to_plan"]), "Blocked": _Fact(row["is_blocked"]),
            "Project": _link(row, "project"), "Task Type": _link(row, "task_type"),
            "Urgency": _Fact(row["urgency"]), "Importance": _Fact(row["importance"]),
            "Deadline": _date_time(row["deadline_at"] or row["deadline_date"], zone),
            "Reminder": _date_time(row["reminder_at"], zone),
        })
    if kind:
        overridden = set(_json_list(row["recurrence_overrides_json"])) | set(_json_list(other["recurrence_overrides_json"]))
        for label, column in {"Title": "title", "Task Type": "task_type_id", "Urgency": "urgency",
                              "Importance": "importance", "Ready to Plan": "ready_to_plan"}.items():
            if column not in overridden and not (label == "Title" and kind == "checklist"):
                facts.pop(label, None)
        if kind == "quota_parent":
            facts.pop("Status", None)
    else:
        facts["Position"] = _position(row["position"])
    return _Item(subject, facts, ("Project", "Task Type", "Deadline", "Reminder", "Completion"),
                 (task_id, row["parent_id"]), habit=bool(habit))


def _block(row: _Row, zone: str) -> _Item:
    label = "Actual Block" if row["lane"] == BlockLane.actual else "Planned Block"
    subject = _name(label, row["name"] or row["task"] or row["task_type"])
    if row["start_at"] is None:
        time = _grid(row["start_minute"], row["end_minute"], row["date"])
    else:
        start, end = row["start_at"], row["end_at"]
        finish = _instant(end, zone) if end else "still running"
        time = _Fact((as_utc(start), as_utc(end) if end else None), f"{_instant(start, zone)} to {finish}")
    facts = {"Name": _name_fact(row["name"]), "Lane": _Fact(row["lane"]), "Time": time, "Task": _link(row, "task"),
             "Task Type": _link(row, "task_type")}
    if row["lane"] == BlockLane.actual:
        planned = _name("Planned Block", row["planned_name"])
        if row["planned_start"] is not None:
            planned += f' at {_instant(row["planned_start"], zone)}'
        elif row["planned_minute"] is not None:
            planned += f' on {row["planned_date"]} at {_minute(row["planned_minute"])}'
        facts["Correspondence"] = _Fact(row["planned_block_id"], planned)
    return _Item(subject, facts, ("Time", "Task", "Task Type"), (row["task_id"], row["planned_task_id"]))


def _item(key: _Key, row: _Row, other: _Row) -> _Item:
    model, identity = key
    zone = row.get("zone") or get_settings().app_timezone
    if model is Task:
        return _task(row, other, identity, zone)
    if model is TimeBlock:
        return _block(row, zone)
    if model in (Project, TaskType):
        kind = "Project" if model is Project else "Task Type"
        facts = {"Name": _name_fact(row["name"])}
        if model is Project:
            facts["Position"] = _position(row["position"])
        return _Item(_name(kind, row["name"]), facts)
    if model is RecurringTemplate:
        facts = {label: _Fact(row[column]) for label, column in _SERIES_FIELDS.items()}
        facts["Title"] = _name_fact(row["title"])
        weekdays = tuple(sorted(set(_json_list(row["weekdays_json"]))))
        facts["Weekdays"] = _Fact(weekdays or None, ", ".join(day_abbr[d] for d in weekdays))
        facts["Task Type"] = _link(row, "task_type")
        mode = row["preplanning_mode"]
        facts["Pre-planning"] = _Fact(mode, mode.replace("_", " ").capitalize())
        facts["Position"] = _position(row["position"])
        return _Item(_name("Recurring Task Series", row["title"]), facts, ("Frequency", "Start date", "Task Type"))
    if model is RecurringChecklistItem:
        subject = _name("Checklist Item", row["title"])
        if row["series"]:
            subject += f' in {_quote(row["series"])}'
        return _Item(subject, {"Title": _name_fact(row["title"]), "Position": _position(row["position"]),
                               "Track as Habit": _Fact(row["track_as_habit"])})
    if model is RecurringPreplanningSlot:
        weekday = row["weekday"]
        return _Item(f'pre-planning slot for {_quote(row["series"])}',
                     {"Day": _Fact(weekday if weekday is not None else "all", day_abbr[weekday] if weekday is not None else "Every scheduled day"),
                      "Time": _grid(row["start_minute"], row["end_minute"]), "Position": _position(row["position"])},
                     ("Day", "Time"))
    if model is TimeGoal:
        interval, unit = row["interval"], row["unit"]
        frequency = f'every {unit}' if interval == 1 else f'every {interval} {unit}s'
        facts = {"Task Type": _link(row, "task_type"), "Period": _Fact((interval, unit), frequency),
                 "Start date": _Fact(row["start_date"]), "End date": _Fact(row["end_date"])}
        targets = {f"Target effective {date}": _Fact(minutes, f"{minutes} min") for date, minutes in row["targets"]}
        return _Item(_name("Time Goal for", row["task_type"]), facts | targets,
                     ("Period", "Start date", *tuple(targets)[:1]))
    raise ValueError(f"Unexpected history entity {model}")


def _heading(model: type[Base], before: _Item | None, after: _Item | None) -> str:
    if after is None:
        return f"Removed {before.subject}"
    if before is None:
        if model is Task and (completion := after.facts.get("Completion")) and completion.value:
            return f"Completed {after.subject}"
        if model is Task and after.facts.get("Checked") == _Fact(True):
            return f"Checked {after.subject}"
        return f"Added {after.subject}"
    if model is Task:
        for label, forward, backward in (
            ("In Trash", "Moved {} to Trash", "Restored {} from Trash"),
            ("Archived", "Archived {}", "Unarchived {}"),
            ("Checked", "Checked {}", "Unchecked {}"),
        ):
            old, new = before.facts.get(label), after.facts.get(label)
            if old is not None and new is not None and new != old:
                return (forward if new.value else backward).format(after.subject)
        old, new = before.facts.get("Status"), after.facts.get("Status")
        if new != old and new == _Fact("completed"):
            return f"Completed {after.subject}"
        if new != old and old == _Fact("completed"):
            return f"Removed completion for {after.subject}" if before.habit else f"Reopened {after.subject}"
    return f"Updated {after.subject}"


def _phrases(before: _Item | None, after: _Item | None) -> list[str]:
    if before is None or after is None:
        item = after or before
        return [f"{label} {item.facts[label].display()}" for label in item.highlights
                if label in item.facts and item.facts[label].value is not None]
    result = []
    for label in dict.fromkeys((*before.facts, *after.facts)):
        old, new = before.facts.get(label, _Fact(None)), after.facts.get(label, _Fact(None))
        if old == new:
            continue
        if new.value is None:
            result.append(f"{label} cleared (was {old.display()})")
        elif old.value is None:
            result.append(f"{label} set to {new.display()}")
        else:
            result.append(f"{label} changed from {old.display()} to {new.display()}")
    return result


def _keys(rows: tuple[Base, ...]) -> set[_Key]:
    keys = set()
    for row in rows:
        if isinstance(row, TimeGoalTarget):
            if row.goal_id is not None:
                keys.add((TimeGoal, row.goal_id))
        elif type(row) in _READERS and (identity := inspect(row).identity) is not None:
            keys.add((type(row), identity[0]))
    return keys


def _read_rows(db: Session, keys: set[_Key]) -> dict[_Key, _Row]:
    if not keys:
        return {}
    connection = db.connection()
    result = {}
    for model, statement in _READERS.items():
        ids = [identity for kind, identity in keys if kind is model]
        if ids:
            for row in connection.execute(statement.where(model.__table__.c.id.in_(ids))).mappings():
                result[model, row.id] = dict(row)
    goals = {identity: [] for model, identity in result if model is TimeGoal}
    if goals:
        targets = TimeGoalTarget.__table__.c
        query = (select(targets.goal_id, targets.effective_date, targets.minutes)
                 .where(targets.goal_id.in_(goals)).order_by(targets.effective_date))
        for goal_id, date, minutes in connection.execute(query):
            goals[goal_id].append((date, minutes))
        for identity, entries in goals.items():
            result[TimeGoal, identity]["targets"] = tuple(entries)
    return result


@dataclass
class _Change:
    before: _Row | None
    after: _Row | None


class HistoryEffects:
    def __init__(self) -> None:
        self._changes: dict[_Key, _Change] = {}
        self._pending: tuple[Base, ...] = ()
        self._before: dict[_Key, _Row] = {}

    def before_flush(self, db: Session) -> None:
        self._pending = tuple(db.new | db.dirty | db.deleted)
        self._before = _read_rows(db, _keys(self._pending))

    def after_flush(self, db: Session) -> None:
        keys = _keys(self._pending) | self._before.keys()
        self._record(keys, self._before, _read_rows(db, keys))
        self._pending = ()
        self._before = {}

    def _record(self, keys, before, after):
        for key in sorted(keys, key=lambda key: (key[0].__tablename__, key[1])):
            change = self._changes.setdefault(key, _Change(before.get(key), None))
            change.after = after.get(key)

    def bulk_write(self, execution):
        """Include set-based planner changes that bypass ORM flush events."""
        if not (execution.is_update or execution.is_delete) or execution.is_executemany:
            return None
        statement = execution.statement
        model = next((kind for kind in _READERS if kind.__tablename__ == statement.table.name), None)
        if model is None or model is ActivityState or statement.whereclause is None:
            return None
        db = execution.session
        ids = db.connection().scalars(select(model.id).where(statement.whereclause))
        keys = {(model, identity) for identity in ids}
        before = _read_rows(db, keys)
        result = execution.invoke_statement()
        self._record(keys, before, _read_rows(db, keys))
        return result

    def render(self) -> tuple[str, list[str], list[int]] | None:
        generated = set()
        customized = set()
        for (model, _), change in self._changes.items():
            if model is not RecurringPlannedBlockRealization:
                continue
            before, after = change.before, change.after
            for row in (before, after):
                if row and row["state"] == "untouched":
                    generated.add(row["planned_block_id"])
                elif row:
                    customized.add(row["planned_block_id"] or (before and before["planned_block_id"]))
        primary = None
        headings, details, task_ids = [], [], set()
        for key, change in self._changes.items():
            model, identity = key
            before, after = change.before, change.after
            row = after or before
            if row is None or model is RecurringPlannedBlockRealization:
                continue
            if model is TaskType and (row["name"] == UNSPECIFIED_TASK_TYPE or row["is_merged"]):
                if before and after and not before["is_merged"] and after["merged_into"]:
                    heading = f'Merged Task Type {_quote(before["name"])} into {_quote(after["merged_into"])}'
                    primary = heading
                    headings.append(heading)
                    details.append(f"{heading}.")
                continue
            if model is ActivityState:
                fallback = get_settings().app_timezone
                old = (before and before["reporting_timezone"]) or fallback
                new = (after and after["reporting_timezone"]) or fallback
                if old != new:
                    headings.append("Changed reporting timezone")
                    details.append(f"Changed reporting timezone from {old} to {new}.")
                continue
            if model is Task and row["recurrence_kind"] and (before is None or after is None):
                removed_from_trash = after is None and row["deleted_at"] is not None
                recorded = row["recurrence_kind"] != "quota_parent" and (row["checked"] or row["completed_at"])
                if not (removed_from_trash or recorded):
                    continue
            if model is TimeBlock:
                states = {side["generated"] for side in (before, after) if side}
                generated_untouched = ((identity in generated or "untouched" in states) and
                                       identity not in customized and states <= {None, "untouched"})
                if generated_untouched:
                    continue
            if model is RecurringPreplanningSlot:
                before = before if before and not before["removed_at"] else None
                after = after if after and not after["removed_at"] else None
                if before is None and after is None:
                    continue
            old_item = _item(key, before, after or before) if before else None
            new_item = _item(key, after, before or after) if after else None
            phrases = _phrases(old_item, new_item)
            if before and after:
                for column, label in (("description", "Description"), ("blocking_reason", "Blocking reason"), ("note", "Note")):
                    if before.get(column) == after.get(column):
                        continue
                    if column == "description" and model is Task and row["recurrence_kind"]:
                        overrides = _json_list(before["recurrence_overrides_json"]) + _json_list(after["recurrence_overrides_json"])
                        if column not in overrides:
                            continue
                    phrases.append(f"{label} changed")
            if old_item and new_item and not phrases:
                continue
            heading = _heading(model, old_item, new_item)
            if model is Task and before and after and after["completed_at"] and not before["completed_at"]:
                primary = primary or heading
            headings.append(heading)
            details.append(". ".join([heading, *phrases]) + ".")
            for item in (old_item, new_item):
                if item:
                    task_ids.update(identity for identity in item.task_ids if identity is not None)
        if not details:
            return None
        return primary or headings[0], details, sorted(task_ids)
