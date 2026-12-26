"""Stable Time Goal facts for both Assistant and Task Type deletion reviews."""

from app.core.time import as_utc
from app.models.task_type import TaskType
from app.models.time_goal import TimeGoal


def minutes_label(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if hours and rest else f"{hours} h" if hours else f"{minutes} min"


def period_label(unit: str, interval: int) -> str:
    return f"per {unit}" if interval == 1 else f"every {interval} {unit}s"


def goal_type_guard(kind: TaskType):
    return {"id": kind.id, "path": kind.name, "created_at": as_utc(kind.created_at).isoformat()}


def goal_guard(goal: TimeGoal):
    return {
        "id": goal.id,
        "created_at": as_utc(goal.created_at).isoformat(),
        "task_type_id": goal.task_type_id,
        "unit": goal.unit,
        "interval": goal.interval,
        "start_date": goal.start_date.isoformat(),
        "end_date": goal.end_date.isoformat() if goal.end_date else None,
        "targets": [[t.effective_date.isoformat(), t.minutes] for t in goal.targets],
    }


def goal_summary(goal: TimeGoal) -> str:
    cadence = period_label(goal.unit, goal.interval)
    targets = [f"{minutes_label(t.minutes)} {cadence} from {t.effective_date}" for t in goal.targets]
    if goal.end_date:
        targets.append(f"Ended {goal.end_date}")
    return " · ".join(targets)
