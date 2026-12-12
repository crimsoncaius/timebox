import datetime as dt

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import _create_engine
from app.models.activity import ActivityOperation, ActivityState
from app.models.battle_plan import (
    Project,
    RecurringPlannedBlockRealization,
    RecurringPlannedBlockState,
    RecurringTemplate,
    Task,
    TaskStatus,
)
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.models.time_goal import TimeGoal, TimeGoalTarget
from app.schemas.battle_plan import RecurringTemplateCreate
from app.services import activity_reconciliation, day_service, task_completion_service, time_goals
from app.services.history_effects import HistoryEffects
from app.services.recurrence import habits, templates

TODAY = dt.date(2026, 12, 12)


def instant(hour, minute=0):
    return dt.datetime.combine(TODAY, dt.time(hour, minute), dt.UTC)


@pytest.fixture
def db():
    engine = _create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False) as session:
        @event.listens_for(session, "before_flush")
        def before_flush(db, *_):
            if effects := db.info.get("effects"):
                effects.before_flush(db)

        @event.listens_for(session, "after_flush_postexec")
        def after_flush(db, *_):
            if effects := db.info.get("effects"):
                effects.after_flush(db)

        yield session
    engine.dispose()


def collect(db):
    effects = HistoryEffects()
    db.info["effects"] = effects
    return effects


def test_task_flushes_net_against_persisted_values_and_keep_only_final_details(db):
    task = Task(title="Outline", description="Private outline", deadline_date=TODAY)
    db.add(task)
    db.commit()
    effects = collect(db)
    task.title = "Intermediate title"
    task.description = "Private revision"
    db.flush()
    task.title = "Submit report"
    task.deadline_at = instant(16)
    task.deadline_date = None
    db.flush()

    summary, details, task_ids = effects.render()
    assert summary == "Updated Task “Submit report”"
    assert details == [
        "Updated Task “Submit report”. Title changed from “Outline” to “Submit report”. "
        "Deadline changed from 2026-12-12 to 2026-12-12 16:00 UTC. Description changed."
    ]
    assert task_ids == [task.id]


def test_private_edits_name_only_fields_and_ignore_ephemeral_tasks(db):
    task = Task(title="Outline")
    db.add(task)
    db.commit()
    effects = collect(db)
    task.title = "Temporary title"
    db.flush()
    task.title = "Outline"
    task.description = "Private revision"
    task.blocking_reason = "Private explanation"
    temporary = Task(title="Added and removed")
    db.add(temporary)
    db.flush()
    db.delete(temporary)
    db.flush()
    assert effects.render() == (
        "Updated Task “Outline”",
        ["Updated Task “Outline”. Description changed. Blocking reason changed."],
        [task.id],
    )
    task.description = ""
    task.blocking_reason = None
    db.flush()
    assert effects.render() is None


def test_new_child_is_named_and_filterable_by_parent_and_child(db):
    effects = collect(db)
    project = Project(name="Book")
    category = TaskType(name="writing")
    task = Task(title="Chapter", project=project, task_type=category)
    child = Task(title="Proofread", parent=task)
    db.add(child)
    db.flush()
    task.title = "Final chapter"
    child.checked = True
    db.flush()

    summary, details, task_ids = effects.render()
    assert summary == "Added Project “Book”"
    assert details == [
        "Added Project “Book”.",
        "Added Task Type “writing”.",
        "Added Task “Final chapter”. Project “Book”. Task Type “writing”.",
        "Checked Subtask “Proofread” in “Final chapter”.",
    ]
    assert task_ids == [task.id, child.id]


def test_task_type_changes_show_referenced_names_without_tombstones(db):
    old = TaskType(name="work/drafts")
    new = TaskType(name="work/review")
    task = Task(title="Chapter", task_type=old)
    db.add_all([task, new])
    db.commit()
    effects = collect(db)
    task.task_type = new
    old.name = "__merged_90210_internal"
    old.is_merged = True
    old.merged_into_id = new.id
    db.flush()

    _, details, task_ids = effects.render()
    assert details == [
        "Merged Task Type “work/drafts” into “work/review”.",
        "Updated Task “Chapter”. Task Type changed from “work/drafts” to “work/review”.",
    ]
    assert task_ids == [task.id]


def test_goal_targets_and_timezone_report_changes_but_ignore_activity_state_bookkeeping(db):
    goal = TimeGoal(task_type=TaskType(name="exercise"), unit="day", interval=1, start_date=TODAY,
                    targets=[TimeGoalTarget(effective_date=TODAY, minutes=25)])
    state = ActivityState(id=1, reporting_timezone="America/New_York")
    db.add_all([goal, state])
    db.commit()
    effects = collect(db)
    db.add(TimeGoalTarget(goal_id=goal.id, effective_date=TODAY + dt.timedelta(days=1), minutes=45))
    db.flush()
    db.expire(goal, ["targets"])
    time_goals.change_target(db, goal, 60, TODAY)
    state.reporting_timezone = "Asia/Singapore"
    state.cursor += 1
    state.check_in = {"internal": "secret"}
    db.flush()
    assert effects.render() == (
        "Updated Time Goal for “exercise”",
        ["Updated Time Goal for “exercise”. Target effective 2026-12-13 set to 60 min.",
         "Changed reporting timezone from America/New_York to Asia/Singapore."],
        [],
    )


def test_legacy_and_definitive_blocks_keep_day_names_and_intervals(db):
    category = TaskType(name="work")
    day = Day(date=TODAY)
    task = Task(title="Chapter", task_type=category)
    plan = TimeBlock(lane=BlockLane.planned, task_type=category, task=task, day=day,
                     name="Writing time", start_minute=600, end_minute=660)
    legacy = TimeBlock(lane=BlockLane.actual, task_type=category, day=day, planned_block=plan,
                       start_minute=615, end_minute=650)
    actual = TimeBlock(lane=BlockLane.actual, task_type=category, task=task, name="Research", start_at=instant(7))
    state = ActivityState(id=1, reporting_timezone="Asia/Singapore")
    db.add_all([legacy, actual, state])
    db.commit()
    effects = collect(db)
    plan.start_minute = 570
    legacy.end_minute = 655
    legacy.planned_block_id = None
    actual.end_at = instant(8, 12)
    actual.note = "Private activity note"
    db.flush()

    _, details, task_ids = effects.render()
    assert task_ids == [task.id]
    assert len(details) == 3
    assert any("Writing time”" in d and "09:30 to 11:00" in d for d in details)
    assert any("10:15 to 10:55" in d and "Writing time” on 2026-12-12 at 10:00" in d for d in details)
    assert any("Research”" in d and "16:12 +08" in d and "still running" in d for d in details)
    assert "Private" not in " ".join(details)


def test_activity_replay_drops_rewrites_but_keeps_net_range_changes(db):
    category = TaskType(name="work")
    task = Task(title="Chapter", task_type=category)
    actual = TimeBlock(id=44000, lane=BlockLane.actual, task_type=category, task=task, name="Writing",
                       start_at=instant(7), end_at=instant(10))
    state = ActivityState(id=1)
    db.add_all([actual, state])
    db.flush()
    activity_reconciliation.initialize(db, state)
    baseline = state.reconciliation["baseline"][0]
    baseline["data"]["updated_at"] = instant(11).isoformat()
    db.commit()
    effects = collect(db)
    activity_reconciliation.materialize(db, state, [])
    assert effects.render() is None

    operation = ActivityOperation(operation_id="opaque-operation", device_id="local", sequence=1, cursor=1,
                                  outcome="applied", envelope={"kind": "delete", "action_at": instant(11).isoformat()},
                                  intent={"ranges": [{"start": instant(8).isoformat(),
                                                      "end": instant(9).isoformat(), "data": None}]})
    db.add(operation)
    activity_reconciliation.materialize(db, state, [operation])
    assert len(list(db.scalars(select(TimeBlock)))) == 2
    task.title = "Revise chapter"
    db.flush()
    _, details, task_ids = effects.render()
    assert task_ids == [task.id]
    assert any("Writing" in detail and "08:00" in detail for detail in details)
    assert any("Writing" in detail and "09:00" in detail for detail in details)
    assert "Updated Task “Revise chapter”. Title changed from “Chapter” to “Revise chapter”." in details


def test_recurring_setup_reports_user_choices_and_customized_plans(db):
    effects = collect(db)
    settings = get_settings()
    series = templates.create_template(db, RecurringTemplateCreate(
        title="Practice", mode="scheduled", frequency="daily", start_date=TODAY,
        track_as_habit=True, checklist_titles=["Scales"], preplanning_mode="planned_time",
        preplanning_schedule={"slots": [{"start_minute": 540, "end_minute": 600}]},
    ), settings, commit=False, now=instant(12))
    assert db.scalar(select(RecurringPlannedBlockRealization)) is not None
    _, details, task_ids = effects.render()
    assert len(details) == 3
    assert any("Recurring Task Series “Practice”" in detail for detail in details)
    assert any("Checklist Item “Scales” in “Practice”" in detail for detail in details)
    assert any("pre-planning slot" in detail and "09:00 to 10:00" in detail for detail in details)
    assert task_ids == []
    db.commit()

    effects = collect(db)
    block = db.scalar(select(TimeBlock).where(TimeBlock.task_id.is_not(None)).limit(1))
    day_service._mark_generated_planned_block(db, block, RecurringPlannedBlockState.customized)
    block.start_minute = 525
    db.flush()
    assert effects.render()[0] == "Updated Planned Block “Practice”"
    db.commit()

    effects = collect(db)
    root = db.get(Task, block.task_id)
    subtask, = root.subtasks
    assert subtask.checklist_item_id == series.checklist_items[0].id
    subtask.checked = True
    task_completion_service.record_dated_completion(db, root.id, instant(12), commit=False)
    _, details, task_ids = effects.render()
    assert any("Checked Checklist Item Habit “Scales” (2026-12-12)" in d for d in details)
    assert any("Completed Habit “Practice” (2026-12-12)" in d for d in details)
    assert task_ids == sorted([root.id, subtask.id])


def test_unticking_extra_quota_session_reports_its_removed_completion(db):
    template = RecurringTemplate(title="Practice", mode="quota", frequency="daily", start_date=TODAY,
                                 generation_start_date=TODAY, quota_count=1, track_as_habit=True)
    settings = get_settings()
    db.add(template)
    db.commit()
    habits.tick(db, template.id, TODAY, settings, today=TODAY, now=instant(8))
    habits.tick(db, template.id, TODAY, settings, today=TODAY, now=instant(9))
    extra = db.scalar(select(Task).where(Task.recurrence_kind == "quota_session", Task.session_index == 2))
    assert extra.status == TaskStatus.completed

    effects = collect(db)
    habits.untick(db, template.id, TODAY, settings, today=TODAY)
    summary, details, task_ids = effects.render()
    assert summary == "Removed completion for Habit session “Practice” (Session 2) (2026-12-12)"
    assert "Completion cleared (was 2026-12-12)" in details[0]
    assert task_ids == sorted([extra.parent_id, extra.id])
