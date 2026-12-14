import asyncio
import datetime as dt
import json

from langchain_core.messages import HumanMessage, ToolMessage
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.activity import ActivityState
from app.models.battle_plan import RecurrenceOccurrence, RecurringTemplate, Task, TaskStatus
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.models.time_goal import TimeGoal, TimeGoalTarget
from app.services import assistant_detail_reads as reads
from app.services.assistant_agent import build_agent, task_read_context
from tests.test_assistant_loop import answer, call
from tests.test_assistant_tracking import scripted


def invoke(tool, **args):
    result = asyncio.run(tool.ainvoke(args))
    return json.loads(result) if isinstance(result, str) else result


def saved_block(db, kind, start, end=None, **fields):
    block = TimeBlock(lane=BlockLane.actual, task_type_id=kind.id, start_at=dt.datetime.fromisoformat(start),
                      end_at=dt.datetime.fromisoformat(end) if end else None, note="Private block note", **fields)
    db.add(block)
    db.flush()
    return block.id


def test_chronicle_uses_saved_month_index_in_reporting_zone(monkeypatch):
    monkeypatch.setattr(reads, "utc_now", lambda: dt.datetime.fromisoformat("2026-10-01T02:00:00Z"))
    with Session(get_engine()) as db:
        kind = TaskType(name="Reading")
        db.add_all([kind, ActivityState(reporting_timezone="America/New_York")])
        db.flush()
        saved_block(db, kind, "2026-10-01T00:00:00Z", "2026-10-01T01:00:00Z")
        db.add(Task(title="Completed", status=TaskStatus.completed,
                    completed_at=dt.datetime.fromisoformat("2026-09-29T21:00:00Z")))
        db.commit()

    month = invoke(reads.read_chronicle_month_tool)
    assert month["month"] == "2026-09" and month["today"] == "2026-09-30"
    assert month["days"] == [
        {"date": "2026-09-29", "planned_count": 0, "actual_count": 0, "has_completion": True},
        {"date": "2026-09-30", "planned_count": 0, "actual_count": 1, "has_completion": False},
    ]
    assert invoke(reads.read_chronicle_month_tool, month="2026-10")["days"] == []
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(Day)) == 0


def test_routine_month_reads_saved_completions_without_materializing_due_work(monkeypatch):
    monkeypatch.setattr(reads, "utc_now", lambda: dt.datetime.fromisoformat("2026-06-02T04:00:00Z"))
    with Session(get_engine()) as db:
        june = dt.date(2026, 6, 1)
        series = RecurringTemplate(title="Morning routine", description="Private template description",
                                   mode="scheduled", frequency="daily", start_date=june, generation_start_date=june,
                                   end_date=june.replace(day=3), preplanning_mode="ready_to_plan")
        db.add_all([series, ActivityState(reporting_timezone="Asia/Singapore")])
        db.flush()
        task = Task(title="Saved occurrence", description="Private task description", recurring_template_id=series.id,
                    recurrence_kind="scheduled", status=TaskStatus.completed,
                    completed_at=dt.datetime.fromisoformat("2026-05-31T17:00:00Z"))
        db.add(task)
        db.commit()
        template_id, task_id = series.id, task.id

    calendar = invoke(reads.read_routine_calendar_tool, template_id=template_id, month="2026-05")
    assert (calendar["requested_month"], calendar["month"]) == ("2026-05-01", "2026-06-01")
    assert calendar["completed"] == [{"id": task_id, "title": "Saved occurrence", "date": "2026-06-01"}]
    assert calendar["upcoming"] == ["2026-06-02", "2026-06-03"]
    assert "Private" not in str(calendar)
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(Task)) == 1
        assert db.scalar(select(func.count()).select_from(RecurrenceOccurrence)) == 0
        assert db.scalar(select(func.count()).select_from(TimeBlock)) == 0


def test_goal_drilldown_credits_only_matching_time_inside_selected_period(monkeypatch):
    monkeypatch.setattr(reads, "utc_now", lambda: dt.datetime.fromisoformat("2026-10-01T05:00:00Z"))
    monkeypatch.setattr(reads, "BLOCK_PAGE_SIZE", 1)
    with Session(get_engine()) as db:
        parent, child, other = [TaskType(name=name) for name in ("Exercise", "Exercise/Run", "Read")]
        db.add_all([parent, child, other, ActivityState(reporting_timezone="Asia/Singapore")])
        db.flush()
        start = dt.date(2026, 9, 30)
        goal = TimeGoal(task_type_id=parent.id, unit="day", interval=1, start_date=start,
                        targets=[TimeGoalTarget(effective_date=start, minutes=45)])
        db.add(goal)
        first = saved_block(db, child, "2026-09-30T15:30:00Z", "2026-09-30T16:30:00Z", name="Evening run")
        saved_block(db, other, "2026-10-01T01:00:00Z", "2026-10-01T02:00:00Z")
        running = saved_block(db, parent, "2026-10-01T04:45:00Z")
        db.commit()
        goal_id = goal.id

    period = invoke(reads.read_time_goal_period_tool, goal_id=goal_id)["period"]
    assert (period["start"], period["end"], period["outcome"]) == ("2026-10-01", "2026-10-01", "met")
    assert period["duration_seconds"] == 2700 and period["contributing_blocks"] == 2
    assert period["blocks"] == [{"id": first, "name": "Evening run", "task_type": "Exercise/Run",
                                 "start_at": "2026-09-30T23:30:00+08:00", "end_at": "2026-10-01T00:30:00+08:00",
                                 "credited_seconds": 1800}]
    historical_week = invoke(reads.read_time_goal_period_tool, goal_id=goal_id, week="last_week",
                             offset=period["next_offset"])
    assert historical_week["week_start"] == "2026-09-21" and historical_week["week_minutes_by_day"] == {}
    next_page = historical_week["period"]
    assert [(row["id"], row["end_at"], row["credited_seconds"]) for row in next_page["blocks"]] == [(running, None, 900)]
    assert next_page["next_offset"] is None and "Private" not in str(next_page)


def test_graph_reads_current_activity_with_server_clock_and_no_private_text(monkeypatch):
    now = dt.datetime.fromisoformat("2026-10-01T05:00:30Z")
    monkeypatch.setattr(reads, "utc_now", lambda: now)
    assert invoke(reads.read_current_activity_tool)["current"] is None
    with Session(get_engine()) as db:
        assert db.get(ActivityState, 1) is None
        kind, task = TaskType(name="Work"), Task(title="A task", description="Private task description")
        db.add_all([kind, task, ActivityState(enabled=True, cursor=7, reporting_timezone="Asia/Singapore")])
        db.flush()
        block_id = saved_block(db, kind, "2026-10-01T04:58:00Z", name="Review", task_id=task.id)
        db.commit()
        task_id, kind_id = task.id, kind.id

    graph = build_agent(scripted(call("read_current_activity"), answer()))
    result = asyncio.run(graph.ainvoke({"messages": [HumanMessage("What is running?")]}))
    evidence, = [json.loads(msg.content) for msg in result["messages"] if isinstance(msg, ToolMessage)]
    assert evidence == {"kind": "current_activity", "server_at": now.isoformat(),
                        "server_local_at": "2026-10-01T13:00:30+08:00", "reporting_timezone": "Asia/Singapore",
                        "current": {"id": block_id, "name": "Review", "task_type": {"id": kind_id, "path": "Work"},
                                    "task": {"id": task_id, "title": "A task"},
                                    "start_at": "2026-10-01T12:58:00+08:00", "running_seconds": 150}}
    with Session(get_engine()) as db:
        state = db.get(ActivityState, 1)
        assert state.check_in is None and state.reconciliation is None and state.cursor == 7


def test_recording_overlap_uses_half_open_intervals_and_assistant_time_resolution(monkeypatch):
    sent_at = dt.datetime.fromisoformat("2025-11-02T07:30:00Z")
    monkeypatch.setattr(reads, "utc_now", lambda: sent_at + dt.timedelta(minutes=5))
    with Session(get_engine()) as db:
        kind = TaskType(name="Reading")
        task = Task(title="Study notes", description="Private task description")
        db.add_all([kind, task, ActivityState(reporting_timezone="America/New_York")])
        db.flush()
        saved_block(db, kind, "2025-11-02T05:00:00Z", "2025-11-02T05:30:00Z")
        second = saved_block(db, kind, "2025-11-02T06:00:00Z", "2025-11-02T06:30:00Z", task_id=task.id)
        running = saved_block(db, kind, "2025-11-02T07:00:00Z")
        db.commit()
        task_id = task.id

    check = reads.check_recording_overlap_tool
    token = task_read_context.set({"sent_at": sent_at, "zone": "America/New_York"})
    try:
        local = {"date": {"kind": "day_offset", "days": 0}, "local_time": "01:00"}
        assert "ambiguous" in invoke(check, start=local, end="2025-11-02T06:30:00Z")["error"]
        overlap = invoke(check, start={**local, "utc_offset": "-05:00"}, end="2025-11-02T06:30:00Z")
        assert overlap["has_overlap"] and overlap["start_at"] == "2025-11-02T01:00:00-05:00"
        block, = overlap["conflicts"]
        assert block["overlap_seconds"] == 1800
        partial = invoke(check, start="2025-11-02T06:15:00Z", end="2025-11-02T06:45:00Z")
        assert partial["conflicts"][0]["overlap_seconds"] == 900
        assert block["id"] == second and block["task"] == {"id": task_id, "title": "Study notes"}
        assert "Private" not in str(overlap)
        clear = invoke(check, start="2025-11-02T05:30:00Z", end="2025-11-02T06:00:00Z")
        assert not clear["has_overlap"] and clear["conflicts"] == []
        start, end = [{"kind": "relative_minutes", "minutes": n} for n in (-60, 0)]
        relative = invoke(check, start=start, end=end)
        assert relative["end_at"] == "2025-11-02T02:30:00-05:00"
        assert [(block["id"], block["running"]) for block in relative["conflicts"]] == [(running, True)]
        assert relative["conflicts"][0]["overlap_seconds"] == 1800
        assert "Private" not in str(relative)
        assert "future" in invoke(check, start=start, end={**end, "minutes": 1})["error"]
        assert "before" in invoke(check, start=end, end=end)["error"]
    finally:
        task_read_context.reset(token)
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(TimeBlock)) == 3
        assert db.get(ActivityState, 1).cursor == 0
