"""Project strength sessions over the existing Actual Block journal.

An ordinary matching block is a time-only session until its first edit. The
journal source survives corrections, whereas a fragment's numeric ID can move.
"""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import or_, select

from app.models.time_block import BlockLane, TimeBlock
from app.schemas.activity import ActivityCommand
from app.services import activity_selection, activity_service, task_type_service
from app.services.activity_reconciliation import instant, stamp
from app.services.task_type_paths import is_descendant_path


def require(condition, message="Record unavailable. Refresh and check the selected IDs."):
    if not condition:
        raise ValueError(message)


def source(row):
    return row.activity_source or f"baseline:{row.id}"


def new_session(key, name, at, sources):
    return dict(
        id=key,
        name=name or "Workout",
        notes="",
        partial=False,
        exercises=[],
        sources=sources,
        start=stamp(at),
        created=stamp(at),
        updated=stamp(at),
    )


def resolve_links(db, ids):
    return list(
        dict.fromkeys(
            t.id
            for id in ids
            if (t := task_type_service.get_task_type(db, id))
            and t.name != task_type_service.UNSPECIFIED_TASK_TYPE
        )
    )


def matching_types(types, ids):
    roots = [t.name for t in types if t.id in ids]
    return {t.id for t in types if t.id in ids or any(is_descendant_path(path, t.name) for path in roots)}


def available_plans(db, timezone, allowed, now):
    return [
        dict(
            id=p["id"],
            name=p["name"] or p["task_title"] or "Workout",
            task_type_id=p["task_type_id"],
            start=p["start_at"],
            end=p["end_at"],
        )
        for p in activity_selection.plans(db, timezone)
        if p["task_type_id"] in allowed and instant(p["start_at"]) <= now < instant(p["end_at"])
    ]


class Timeline:
    def __init__(self, db, allowed, data, *, reading_at=None):
        self.allowed = allowed
        self.blocks = {}
        self.current = None
        self.linked = defaultdict(list)
        self.starts = set()
        rows = select(TimeBlock).where(TimeBlock.lane == BlockLane.actual, TimeBlock.start_at.is_not(None))
        if reading_at is not None:
            rows = rows.where(
                or_(
                    TimeBlock.task_type_id.in_(allowed),
                    TimeBlock.end_at.is_(None),
                    TimeBlock.start_at >= reading_at - timedelta(hours=2),
                )
            )
        for row in db.scalars(rows.order_by(TimeBlock.start_at, TimeBlock.id)):
            self.blocks[row.id] = row
            self.starts.add(instant(row.start_at))
            if row.end_at is None:
                self.current = row
            if row.task_type_id in allowed:
                self.linked[source(row)].append(row)

        self.sessions = dict(data.get("workouts", {}))
        claimed = set(data.get("discarded", []))
        for workout in self.sessions.values():
            if "source" in workout:  # Previous single-interval records.
                workout["sources"] = [workout.pop("source")]
            claimed.update(workout["sources"])
        for ref, blocks in self.linked.items():
            if ref not in claimed:
                key = str(uuid5(NAMESPACE_URL, "timebox/workout/" + ref))
                self.sessions[key] = new_session(key, blocks[0].name, blocks[0].start_at, [ref])
                self.sessions[key]["original_types"] = {ref: blocks[0].task_type_id}

    def intervals(self, session):
        return sorted(
            (row for ref in session["sources"] for row in self.linked.get(ref, [])),
            key=lambda b: instant(b.start_at),
        )

    def project(self, session, now):
        blocks = self.intervals(session)
        recent = blocks[-1] if blocks else None
        end = instant(recent.end_at) if recent and recent.end_at else None
        intervals = [
            dict(id=b.id, start=stamp(b.start_at), end=stamp(b.end_at) if b.end_at else None) for b in blocks
        ]
        elapsed = sum(
            ((instant(b.end_at) if b.end_at else now) - instant(b.start_at)).total_seconds() for b in blocks
        )
        return dict(
            id=session["id"],
            name=session["name"],
            notes=session["notes"],
            partial=session["partial"],
            exercises=session["exercises"],
            created=session["created"],
            updated=session["updated"],
            activity=recent.id if recent else None,
            activity_name=recent.name if recent else None,
            task_type_id=recent.task_type_id if recent else None,
            status="detached" if recent is None else "finished" if end else "active",
            intervals=intervals,
            duration_seconds=max(0, int(elapsed)),
            start=intervals[0]["start"] if intervals else session["start"],
            end=stamp(end) if end else None,
            resumable=bool(
                end
                and not session.get("finished")
                and end in self.starts
                and timedelta(0) <= now - end <= timedelta(hours=2)
            ),
            habit_credited=bool(session.get("credited")),
        )

    def active(self):
        if self.current is not None:
            ref = source(self.current)
            return next(
                (w for w in self.sessions.values() if ref in w["sources"] and ref in self.linked), None
            )


class Journal:
    """Run each transition and its workout mutation under the same Activity State lock."""

    def __init__(self, db, state, timezone, command, timeline, at, *, confirmed_at=None):
        self.db = db
        self.state = state
        self.timezone = timezone
        self.command = command
        self.timeline = timeline
        self.at = at
        # A backdated Assistant transition is authored at confirmation. Order it
        # after the activity it just observed, even if that too was backdated.
        self.action_at = confirmed_at or at

    def apply(self, kind, *, target=None, effective=None, **kwargs):
        op = ActivityCommand(
            operation_id=uuid4(),
            device_id=f"workout-{uuid4()}",
            sequence=1,
            action_at=self.action_at,
            calibration=dict(server_at=datetime.now(UTC), offset_ms=0),
            base_cursor=self.state.cursor,
            effective=effective or dict(mode="instant", at=self.at),
            target_id=target,
            kind=kind,
            **kwargs,
        )
        result = activity_service.execute(self.db, op, self.timezone, commit=False, credit_workout=False)
        require(result.acknowledgement.outcome == "applied", "Activity changed. Refresh first.")
        return str(op.operation_id)

    def _linked_type(self, prefs):
        # Resolve the queued selection like the saved links, keeping the command intact for retries.
        type_id = self.command.task_type_id
        ids = prefs.task_type_ids if type_id is None else resolve_links(self.db, [type_id])
        require(ids and ids[0] in self.timeline.allowed, "Choose a linked workout Task Type.")
        return ids[0]

    def begin(self, prefs, name):
        c = self.command
        current = self.timeline.current
        if c.planned_block_id:
            plan = self.db.get(TimeBlock, c.planned_block_id)
            require(
                plan and plan.lane == BlockLane.planned and plan.task_type_id in self.timeline.allowed,
                "Select a matching workout plan.",
            )
            type_id = plan.task_type_id
        else:
            type_id = self._linked_type(prefs)
        self.started_type = type_id
        if c.action == "historical":
            require(c.end <= datetime.now(UTC), "Provide a completed time range.")
            return self.apply(
                "add",
                effective=dict(mode="range", at=c.start, end=c.end),
                task_type_id=type_id,
                name=name,
                planned_block_id=c.planned_block_id,
            )
        current_id = current.id if current else None
        require(current_id == c.expected_current, "The current activity changed. Confirm switching first.")
        require(not self.timeline.active(), "Resume the active workout first.")
        # A delayed command must never repaint intervening recorded time.
        require(
            not any(row.end_at and instant(row.end_at) > self.at for row in self.timeline.blocks.values())
            and (not current or instant(current.start_at) < self.at),
            "Activity time changed. Review before starting.",
        )
        return self.apply(
            "switch" if current else "start",
            target=current_id,
            task_type_id=type_id,
            planned_block_id=c.planned_block_id,
            name=name,
        )

    def stop(self, session):
        require(self.timeline.active() is session, "This workout has already stopped.")
        current = self.timeline.current
        require(self.at > instant(current.start_at), "Finish time must follow start time.")
        self.apply("stop", target=current.id)

    def delete_intervals(self, blocks):
        # A stop may have just closed the final block. Re-read the materialized range.
        for block in blocks:
            row = self.db.get(TimeBlock, block.id, populate_existing=True)
            require(row and row.end_at, "Refresh the workout before deleting recorded time.")
            self.apply(
                "delete",
                target=row.id,
                effective=dict(mode="range", at=instant(row.start_at), end=instant(row.end_at)),
            )

    def restore(self, session, prefs):
        type_id = self._linked_type(prefs)
        blocks = [b for b in self.timeline.blocks.values() if source(b) in session["sources"]]
        require(blocks, "The original activity was deleted. Link another workout interval.")
        for row in blocks:
            original = session.get("original_types", {}).get(source(row))
            restored = task_type_service.get_task_type(self.db, original) if original else None
            self.apply(
                "edit",
                target=row.id,
                task_type_id=restored.id if restored and restored.id in self.timeline.allowed else type_id,
                effective=dict(
                    mode="range", at=instant(row.start_at), end=instant(row.end_at) if row.end_at else None
                ),
            )
