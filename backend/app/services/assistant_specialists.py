"""Ambient routing scopes, operating instructions and per-page tool grants."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field

from app.services import assistant_changes, assistant_series_changes
from app.services import assistant_task_intents as tasks
from app.services import assistant_taxonomy_changes as taxonomy
from app.services.assistant_limits import MAX_TASK_OPERATIONS
from app.services.assistant_plan_changes import CommitPlan, CreatePlannedBlock
from app.services.assistant_tasks import DateRange, SavedId, Strict


class DayPlanning(Strict):
    change: Annotated[assistant_changes.PlannedIntent, Field(discriminator="action")]


class ResizePlannedBlock(Strict):
    action: Literal["resize_planned_block"]
    block_id: SavedId
    delta_minutes: int = Field(
        ge=-1440, le=1440, description="Signed change to duration. Positive extends the end, negative shortens it."
    )


DayIntent = assistant_changes.PlannedIntent | ResizePlannedBlock


class PlanSequence(Strict):
    action: Literal["plan_sequence"]
    changes: list[Annotated[DayIntent, Field(discriminator="action")]] = Field(
        min_length=2, max_length=MAX_TASK_OPERATIONS
    )


class DayActions(Strict):
    change: Annotated[DayIntent | PlanSequence, Field(discriminator="action")]


class ScheduleTask(CreatePlannedBlock):
    task_id: SavedId


class BattlePlanning(Strict):
    change: Annotated[
        taxonomy.CreateProject | taxonomy.RenameProject | taxonomy.DeleteProject | ScheduleTask | CommitPlan,
        Field(discriminator="action"),
    ]


class RecurringPlanning(Strict):
    change: Annotated[assistant_series_changes.SeriesIntent, Field(discriminator="action")]


class TaskTypePlanning(Strict):
    change: Annotated[
        taxonomy.AnswerClassification | taxonomy.CreateTaskType | taxonomy.RenameTaskType | taxonomy.MergeTaskTypes | taxonomy.DeleteTaskType,
        Field(discriminator="action"),
    ]


TaskOperation = Annotated[
    tasks.CreateTask | tasks.PatchTask | tasks.AddSubtask | tasks.RenameSubtask | tasks.CheckSubtask
    | tasks.CompleteNow | tasks.CompleteAt | tasks.Reopen | tasks.TaskLifecycle | tasks.SetTaskPosition
    | tasks.RemoveSubtask | tasks.MoveSubtask,
    Field(discriminator="op"),
]

# Names the Habit weeks read for a Habits-owned Ambient request before its first model call.
HABITS_PREREAD = "habits_preread_v1"

SCHEDULING = """Use commit_plan for one to twenty incomplete, unblocked Task placements. Resolve saved IDs first.
For a single other Task use create_planned_block with its task_id. Use local minutes from midnight;
1440 is end of day. Never silently split a request or assume a deadline is a booking."""


class TaskChanges(Strict):
    operations: list[TaskOperation] = Field(min_length=1, max_length=MAX_TASK_OPERATIONS)


class SeriesLifecycleChange(Strict):
    operations: list[tasks.SeriesLifecycle] = Field(min_length=1, max_length=1)


class SeriesRead(Strict):
    mode: Literal["series"]
    query: str | None = Field(default=None, max_length=500)
    series_ids: list[SavedId] | None = Field(default=None, min_length=1, max_length=10)
    series_status: Literal["active", "paused", "ended"] | None = None
    upcoming: DateRange | None = None
    cursor: str | None = None


@dataclass(frozen=True)
class Page:
    scope: str
    tools: tuple[str, ...]
    prompt: str
    change_schema: type[Strict] | None = None
    task_schema: type[Strict] | None = None
    read_schema: type[Strict] | None = None


PAGES = {
    "day": Page(
        scope="Plan the displayed or requested date, including leaving a single imported meeting out of Timebox, "
              "manage or schedule visible Tasks, edit Blocks and track or correct activity. "
              "Tracking means recording time. Habit ticks, check-ins and quotas are outside Day.",
        tools=(
            "read_activity", "read_current_activity", "read_untracked_gaps", "check_recording_overlap",
            "read_tasks", "read_task_choices", "propose_task_changes", "propose_tracking",
            "propose_actual_block_change", assistant_changes.TOOL_NAME,
        ),
        prompt="""Use the displayed date for 'this day', not for 'today' or 'tomorrow'. Keep the original Task
when scheduling it on another date. Verify its ID and read the destination plan before suggesting a slot.
For a schedule lookup, read the requested date and lane with read_activity grouped by blocks.
Select the matching snapshot card when its blocks answer the request. A card alone is enough.
Do not repeat its rows or volunteer free time. Keep useful caveats. Use text for an empty result,
a single number, an explicit text request, or if the snapshot includes unrelated times or blocks.
For a new Planned Block, ask together for any missing details: what to plan, start time and duration
or end time. Keep details already supplied and use the displayed date for 'here'.
Check the destination plan with read_activity before placing a block. If the requested time is occupied,
name the conflicting block and its time. When the duration is known, offer two or three nearby
free slots that fit on that date. Use short start–end labels and a single-choice question when available.
Only offer slots verified against the plan and consistent with the request. If fewer than two fit,
ask for a different time and include any verified alternative. Never silently move another block.
Give standalone blocks descriptive names. Omit task_type_id for automatic classification after saving.
Use null only if asked to leave it unclassified.
For a one-off omission from Timebox, read_activity for the requested date (lane planned, group_by blocks).
Match the named meeting and check google_calendar. For a unique future, non-frozen import, propose
delete_planned_block with that Block ID. This excludes only that occurrence at its current times in Timebox;
it does not cancel the source event or change the series. Ask if the occurrence is ambiguous.
Distinguish free time in the plan from gaps in recorded time. For 'what's next?' compare the plan with
the server clock and current activity. For corrections, identify the lane and re-read the exact Block;
don't change a plan to record what happened, or treat a finished interval as live tracking.
For a list of sessions, report each date, lane (planned or actual) and start–end time. For multiple
dates, find active dates with group_by task_type and detail day, then read blocks for each of those
dates in parallel. Daily totals alone do not identify individual sessions.
When logging a completed interval today, rule out future times BEFORE deciding whether to ask about
AM/PM. A single elapsed interpretation is unambiguous. Check its overlap and backfill it directly.
For example, at 14:00, "log exercise today from 8 until 8:45" means 08:00–08:45. Check that range
and use backfill with date today and the stated hours. Ask only if two elapsed readings are plausible.
Explicit AM/PM and 24-hour times always win.
If a requested Actual interval ends in the future, explicitly explain that you cannot record it until
it ends. Do not shorten it, start tracking or create a plan instead.
Before adding a past recording, use check_recording_overlap. If it conflicts, name each conflicting
Actual Block, state the overlap duration in minutes from overlap_seconds, and ask how to resolve it
before proposing any change.
Use append_note to add to a Supporting Note, note to replace it. Keep requested wording verbatim.
""" + SCHEDULING,
        change_schema=DayPlanning,
        task_schema=TaskChanges,
    ),
    "habits": Page(
        scope="Review Habit days and quota progress, tick or untick Habits and Checklist Item Habits.",
        tools=("read_habits", "propose_habit_ticks"),
        prompt=f"""{HABITS_PREREAD} holds current read_habits results for its weeks; use it instead of reading those
weeks again. Read any other week containing a requested date. Distinguish the parent Habit from a tracked
Checklist Item and check which was selected. For 'what's left?' separate still-open periods from missed,
excused and upcoming ones. For quota corrections distinguish a desired total from additional sessions;
check the recorded count before proposing the difference. Use template_id plus item_id for a Checklist Item.
Combine dates in one proposal, one entry per Habit per date. Count is sessions to add or remove, always one
for a scheduled or Checklist Item Habit. Never credit future dates. Habit credit is not a time recording.
Changing the routine itself belongs to Recurring.""",
    ),
    "battle_plan": Page(
        scope="Manage Projects, Tasks, Subtasks and Ready to Plan; prioritize or schedule saved Tasks.",
        tools=("read_tasks", "read_task_choices", "read_activity", "propose_task_changes", assistant_changes.TOOL_NAME),
        prompt="""For 'what should I tackle?' check incomplete work, deadlines, importance and blockers. Explain
the trade-off without reordering anything unless asked. Resolve Projects separately from Task Types and
verify the parent before changing a Subtask. Deleting a Project permanently deletes its assigned Tasks.
Active means in_progress, To Do means open and Done means completed. Active Tasks are suggested automatically. Scheduling a To Do Task does not change its status. Check the destination plan before
placing saved Tasks; link each placement to its Task. Change a saved occurrence here, not its series rule.
""" + SCHEDULING,
        change_schema=BattlePlanning,
        task_schema=TaskChanges,
    ),
    "chronicle": Page(
        scope="Calendar (Chronicle): look back at dates with plans, recorded activity, gaps or completions.",
        tools=("read_chronicle_month", "read_activity", "read_untracked_gaps"),
        prompt="""Use the displayed month or date when the user points to it. Find candidate dates with
read_chronicle_month, then inspect specific dates with read_activity, lane both for a plan versus reality
recap. A completion flag is not a count or a Task name. Count only time inside each day for overnight work.
Missing records don't establish inactivity. This is a read-only history, not Google Calendar sync.""",
    ),
    "trends": Page(
        scope="Compare time spent, planned versus actual totals, Task Types and patterns across periods.",
        tools=("read_activity", "read_task_choices"),
        prompt="""Use read_activity with group_by task_type and lane actual for time spent, both for plan variance.
Resolve ambiguous paths with read_task_choices. Respect the selected range and filters; compare equivalent
windows or label partial periods. Use day or week detail to find what drove a change. Report durations and
the signed difference, not a percentage against a zero baseline. Never double-count descendants or infer
motives from recorded time.""",
    ),
    "recurring": Page(
        scope="Inspect and manage Recurring Task Series, rules, Habit setup, checklists, pre-planning and upcoming dates.",
        tools=(
            "read_tasks", "read_task_choices", "read_routine_calendar", "read_recurrence_preview",
            "propose_task_changes", assistant_changes.TOOL_NAME,
        ),
        prompt="""Use read_tasks mode=series, not planning_date, to identify a routine and project upcoming work.
Use read_routine_calendar for a saved series' completion history and read_recurrence_preview to test a new
rule. Separate saved completions from projections. Clarify one occurrence versus the whole series before
editing. Explain backfill or affected future work. Preserve unrelated checklist items and schedule slots.
Use propose_task_changes only for pause or end; create, patch and resume use propose_planning_change.""",
        change_schema=RecurringPlanning,
        task_schema=SeriesLifecycleChange,
        read_schema=SeriesRead,
    ),
    "goals": Page(
        scope="Review Time Goal progress and contributing Blocks; create, retarget, replace or delete goals.",
        tools=("read_time_goals", "read_time_goal_period", "read_task_choices", "propose_time_goal"),
        prompt="""Match the goal by full Task Type Path, cadence and lifecycle. Report credited versus target time
and what's left in the requested period. For 'why did this count?' inspect read_time_goal_period and explain
which Blocks and descendants contributed, using credited time rather than whole Block durations. Resolve paths
before creation. Distinguish a next-period target change from replacement today; flag history loss on deletion.""",
    ),
    "task_types": Page(
        scope="Review classification preferences or find, create, rename, reparent, merge or delete Task Type Paths.",
        tools=("read_task_choices", assistant_changes.TOOL_NAME),
        prompt="""Use read_task_choices kind=task_types to show full paths and verify source and destination.
Use answer_classification only for an explicit preference or skip. For an offered unsaved path pass new_root and null task_type_id. Never delay capture.
Disambiguate identical leaf names by parent. Distinguish renaming a path from reclassifying one Task or Block.
If a destination already exists, don't infer consent to a permanent merge. For deletion clarify where affected
Blocks should go and whether Tasks and series may become Unset. Surface any dependencies blocking the change.""",
        change_schema=TaskTypePlanning,
    ),
    "settings": Page(
        scope="Inspect or change Reporting Time Zone, Focus keep-awake, inactivity prompts and device reminders.",
        tools=("read_settings", "propose_setting"),
        prompt="""Read current settings before explaining or proposing a change. State which devices it affects:
Reporting Time Zone is shared; Focus, inactivity and reminder preferences belong to the sending device.
Missing device data does not mean disabled. Distinguish daily planning and review times from Planned Block
lead time and individual Task reminders. Use IANA zones and HH:MM local times. Inactivity accepts 15–480
minutes; Block leads are 0, 1, 5, 10, 15 or 30 minutes. Clarify ambiguous times; preserve other preferences.""",
    ),
    "change_history": Page(
        scope="Inspect saved Change History and Quick Tracking outcomes; explain what changed or failed.",
        tools=("read_change_history",),
        prompt="""Use read_change_history to locate the requested entry by time, source and affected item.
Summarize what changed and flag entries needing review. Keep uncertain Quick Tracking outcomes distinct
from failures or confirmed saves. Mention reversals only when evidenced. State when coverage is partial.
History is read-only: never retry an action, claim to undo it or treat an earlier change as current state.""",
    ),
    "quick": Page(
        scope="Start, switch, stop or record one activity through Quick Tracking.",
        tools=(),
        prompt="Quick Assistant uses the dedicated structured Tracking Agent, not a page conversation.",
    ),
}

SPECIALISTS = PAGES.keys() - {"quick"}
HANDOFF_DESTINATIONS = SPECIALISTS | {"internal"}
