# Timebox

Timebox plans intended activities, records time spent on work and non-work activities, and tracks the tasks that those activities may advance.

## Language

**Project**:
A named, finite group of related Battle Plan Tasks that advances a specific outcome. Deadlines belong to individual Battle Plan Tasks.
_Avoid_: Parent Task, Task Type

**Project Color**:
The single dedicated visual color that identifies Projects throughout the Android application. It is distinct from the yellow accent used for other UI meanings.
_Avoid_: Per-Project Color, Project Accent Palette

**Project Deletion**:
The destructive removal of a Project and every Battle Plan Task assigned to it. It requires explicit confirmation.
_Avoid_: Unassigning a Project, archiving a Project

**Battle Plan Task**:
An independently meaningful unit of work that can be scheduled and completed in its own right. It may contain Subtasks and have zero or more Planned Blocks and Actual Blocks.
_Avoid_: Time block, scheduled block

**Task Description**:
Optional freeform context attached to one Battle Plan Task or Session Task. It persists across every Planned Block and Actual Block linked to that Task.
_Avoid_: Actual Block Note, journal entry

**Parent Task**:
A Battle Plan Task whose execution is decomposed into first-level Subtasks. Its completion remains explicit and resolves its Subtasks without changing their checked states.
_Avoid_: Epic, subtask group

**Subtask**:
A non-exhaustive, first-level execution checkpoint within a Parent Task. It is not independently schedulable, and its checked state does not determine Parent Task completion. It has a title only and no Task Description; its title can be renamed while its Parent Task is incomplete, whether or not it is checked.
_Avoid_: Child task, nested task

**Task Type**:
The reusable category of work. Every Planned Block and Actual Block has one; a Battle Plan Task or Recurring Task Series may have one. `unspecified` is the fixed, non-renamable and undeletable neutral category when a Block is unclassified.
_Avoid_: Task, tag, Block Name

**Unset**:
The absence of a Task Type on a Battle Plan Task or Recurring Task Series. It is not the `unspecified` Task Type.
_Avoid_: unspecified, empty type

**Inferred Task Type**:
An editable default based on a new activity's name. It can be an existing Task Type or a proposed new path. Saving applies the default unless the user chose another type or explicitly cleared the field. Previewing a path never creates it.

**Task Type Recommendation**:
An optional proposed existing Task Type based on a Battle Plan Task, Session Task, or Recurring Task Series name, a Block Name, or text entered into a Task Type picker. It requires explicit acceptance and is distinct from a match against a Task Type Path.
_Avoid_: Automatic classification, new category

**Task Type Path**:
The hierarchical name of a Task Type, as ancestor segments then a leaf. Each prefix is itself a Task Type.
_Avoid_: tag, folder, category tree

**Task Type Rename**:
A change to an existing Task Type's name that preserves its identity and associated work, including historical Planned Blocks and Actual Blocks, which display the new name. Renaming a Task Type Path also renames its descendants and may move the branch under another parent.
_Avoid_: Reclassification, Task Type replacement

**Task Type Merge**:
The permanent consolidation of one Task Type branch into an existing Task Type branch: matching descendants combine and unmatched descendants move under the surviving branch. All associated work, including historical records, follows the surviving Task Types, and reporting combines that work.
_Avoid_: Task Type Rename, Task deletion

**Block Name**:
An optional user-defined identity for one Planned Block or Actual Block, distinct from its reusable Task Type and supporting Note. It remains the Block's own identity regardless of Battle Plan Task linkage.
_Avoid_: Label, title, tag, Task Type

**Supporting Note**:
Optional freeform context attached to one Planned Block or Actual Block. It does not become part of a linked Task's Description.
_Avoid_: Task Description, journal entry

**Transient Feedback**:
A short-lived, in-application presentation that communicates feedback or offers a follow-up action. It includes general feedback, Trash undo, Task Completion undo, and in-app Task Reminders; it excludes validation, persistent errors, loading states, and native OS notifications.
_Avoid_: Toast, notification, banner

**Transient Feedback Variant**:
The semantic form of Transient Feedback: general feedback, destructive undo, recoverable failure, or navigational feedback. Variants share a visual family while retaining their own actions, urgency, lifetime, and dismissal behavior.
_Avoid_: One-size-fits-all toast

**Work Mode**:
The legacy execution surface that combines plan-following time recording with an immersive view. Its successor separates Activity Tracking from Focus Mode.
_Avoid_: Task detail, Task status, timer mode

**Activity Tracking**:
Continuous recording of time in Actual Blocks while enabled, independently of Focus Mode or a Planned Block. Starting can adopt a covering Planned Block or use an explicit selection. Named standalone agent captures can start under `unspecified` while Timebox classifies them after saving. Starting or switching may take effect from an earlier instant, replacing recorded time from that instant onward. Switching activities continues the record; stopping tracking leaves subsequent time unrecorded. A Current Activity that already has the covering Planned Block's Task Type and Task can count toward that Planned Block without switching, remaining one continuous Actual Block.
_Avoid_: Work Mode, Focus session

**Offline**:
A condition in which Timebox cannot reach the server, whether for loading content or for confirming changes. Local recording can continue, and content already on the device stays visible.
_Avoid_: disconnected, airplane mode

**Server Problem**:
A condition in which the server is reachable but fails to answer a request. Local changes are kept until it recovers. It is distinct from Offline.
_Avoid_: server error, HTTP error, outage

**Unsynced**:
A condition in which local Activity Tracking changes have not been confirmed by the server.
_Avoid_: pending, dirty, Change not confirmed

**Synced**:
A condition in which Activity Tracking has a confirmed snapshot and no unconfirmed local changes.
_Avoid_: All caught up, sync complete

**Current Activity**:
The work or non-work activity represented by the running Actual Block, using its Block Name, Task Type, and optional Battle Plan Task linkage. It may be unnamed and unclassified.
_Avoid_: Current Task, Activity catalog

**Quick Tracking**:
A spoken or typed request to record an activity immediately, without a separate confirmation. A synced start or switch shows its Task Type and offers an immediate correction. Its result can also be checked and corrected in Change History. An uninterpreted request is not recorded activity.
_Avoid_: Tracking Proposal, scheduled activity

**Failed Quick Tracking Attempt**:
A Quick Tracking attempt known not to have recorded its requested activity, retaining the original command when captured and the reason it failed for inspection in Needs review. A speech capture failure may have no transcript; an uncertain recording outcome is not yet a confirmed failure.
_Avoid_: Failed activity, Execution Receipt

**Reporting Time Zone**:
The shared time zone used to divide recorded activity between calendar days on all devices. Changing it changes daily attribution without changing elapsed time.
_Avoid_: Device time zone

**Calendar Week**:
The Monday-through-Sunday period in the Reporting Time Zone used when Timebox displays or groups days by week, including Trends and weekly quotas.
_Avoid_: Locale week, quota-specific week

**Today**:
The calendar date in the Reporting Time Zone that contains the current instant.
_Avoid_: Device today, local today

**Now Line**:
The Day surface marker for the current instant in the Reporting Time Zone. It appears only on Today.
_Avoid_: Playhead, now indicator, current time line, Day view

**Inactivity Prompt**:
A persistent question about whether the Current Activity continues, triggered by available device-inactivity signals. It leaves Activity Tracking running without requiring an answer. Its web presentation is inline; its Android presentation is modal and dismissible to Check-in waiting.
_Avoid_: Periodic check-in, Transient Feedback

**Focus Mode**:
An optional device-local immersive surface for the shared Current Activity, intended to stay visible while the user works with minimal interaction. It is separate from Activity Tracking and has a deliberate, always-available exit that leaves tracking running.
_Avoid_: Work Mode, Tracking mode

**Day Planning**:
The daily activity of allocating Planned Blocks to intended activities. It is performed on the Day surface and can coexist with Activity Tracking.
_Avoid_: Plan Mode, scheduling reminder

**Day Review**:
The daily activity of reflecting on recorded and planned work from the Day surface. It is a prompt, not a separate application surface.
_Avoid_: Day Review screen, report

**Daily Reminder**:
An optional prompt for Day Planning or Day Review at a chosen time. Accounts use the reporting time zone. Single-user schedules stay on the device. Missed prompts are skipped and create no work or overdue state.
_Avoid_: Recurring Task Series, Task Reminder, notification task, Planned Block Reminder

**Task Reminder**:
An optional, one-time nudge at a user-chosen moment for an incomplete Battle Plan Task or Session Task. A Task has at most one. It is independent of the Task's deadline: deadline changes and overdue state neither move, re-arm, nor suppress it. Task Completion clears it.
_Avoid_: Deadline reminder, notification, Daily Reminder, Planned Block Reminder

**Task Reminder Delivery**:
An account-wide presentation of a Task Reminder in the app or through a system notification. The client reports presentation separately from server dispatch. Opening the reminder is a separate action.
_Avoid_: Notification receipt, reminder opened

**Missed Task Reminder**:
A Task Reminder that passed its delivery window without Task Reminder Delivery. It is distinct from a delivered reminder and is not replayed when a device reconnects or gains notification permission.
_Avoid_: Delivered reminder, overdue Task

**Planned Block Reminder**:
An optional prompt at a selected lead time before a Planned Block. It creates no work record. Moving, deleting, adopting or ending a block invalidates its prompt. A matching Current Activity suppresses the reminder.
_Avoid_: Daily Reminder, Task Reminder, block alarm

**Habit Reminder**:
An optional prompt for an outstanding Habit on its intended date. Opening or dismissing the reminder leaves the Habit unchanged.
_Avoid_: Automatic tick, Task Reminder

**Recurring Task Series**:
A recurrence rule and template that produces Task Occurrences. It represents an ongoing routine and does not belong to a Project.
_Avoid_: Recurring template, recurring parent task

**Checklist Item**:
A Subtask title on a scheduled Recurring Task Series that each of its Task Occurrences receives as a Subtask. Flexible quotas do not support Checklist Items. A Checklist Item keeps its identity when renamed or reordered, and a Subtask renamed on one Task Occurrence still belongs to it. A Subtask added to a single Task Occurrence is not a Checklist Item. Ticking a Checklist Item Habit may check or uncheck its Subtask even on a completed Task Occurrence. Checking never completes the Task Occurrence or reverses a Skipped Task Occurrence.
_Avoid_: Checklist entry, template subtask, recurring subtask

**Recurring Pre-planning**:
An optional choice on a scheduled Recurring Task Series to place its Task Occurrences into Ready to Plan when their recurrence periods start, or allocate them to specific Planned Block slots. Ready to Plan carries no assigned day or time; quota routines are outside this choice.
_Avoid_: Automatic scheduling

**Recurring Pre-planning Schedule**:
An optional configuration on a scheduled Recurring Task Series that allocates its eligible Task Occurrences to specific Planned Block slots. A slot that cannot be materialized because it is occupied creates no Planned Block; its Task Occurrence remains available for an explicit Ready to Plan choice.
_Avoid_: Automatic scheduling, recurring time block

**Task Occurrence**:
A Battle Plan Task representing one instance of a Recurring Task Series, with its own completion, Subtask state, Planned Blocks, and Actual Blocks. It does not belong to a Project.
_Avoid_: Recurring series, Quota Tracker

**Skipped Task Occurrence**:
A Task Occurrence whose recurrence period ended without a Task Completion dated within it. It is historical rather than current work and is not created by a manual skip action; a Task Completion later recorded with a date inside that period reverses it.
_Avoid_: Deleted occurrence, missed occurrence

**Quota Tracker**:
A generated progress aggregate for a recurring quota, expressed as completed Session Tasks out of required Session Tasks. Completed Session Tasks may exceed the requirement, and a surplus never carries into the next period. It is derived rather than explicitly completed and does not belong to a Project.
_Avoid_: Recurring Task Series, Parent Task, completable task

**Session Task**:
An individually completable unit of work that contributes to a Quota Tracker. It does not belong to a Project. Session Tasks beyond the requirement exist only once recorded as done.
_Avoid_: Actual Block, Task Occurrence, work session

**Habit**:
A Recurring Task Series or a Checklist Item opted into habit tracking. It has no identity or lifecycle of its own. A series Habit counts every Task Completion of its Task Occurrences or Session Tasks; a Checklist Item Habit counts every checked Subtask belonging to it. Both include history from before opting in. Opting a series in opts in its Checklist Items, including ones added later, except those opted out individually; opting it out opts them all out, and opting it back in clears those individual opt-outs. A Checklist Item can be a Habit while its series is not.
_Avoid_: Goal, Streak task, Habit tracker, Sub-habit, Subtask habit

**Time Goal**:
An independently configured target for Actual Block time attributed to a selected Task Type and all its descendants over a repeating, user-chosen period, presented in its own view without requiring a Recurring Task Series or Task Completion. Separate Time Goals may target a Task Type and its descendants at the same time, with the same recorded time contributing to each applicable goal.
_Avoid_: Session quota, Planned time target

**Time Goal Period**:
A fixed repeating span of a user-chosen number of days, weeks, or months over which a Time Goal is judged, with no surplus carried forward; daily cycles anchor to the chosen start date, and weekly or monthly cycles to its Calendar Week or calendar month in the Reporting Time Zone. Progress reflects Actual Blocks through now and later corrections to past records; periods before the goal's chosen start are not judged, and a shortened first period retains its full target.
_Avoid_: Rolling window, Habit Period

**Ended Time Goal**:
A previous Time Goal whose expectations have ended, with its historical targets and results retained in past weeks. Replacing a Time Goal ends the previous version; there is no separate archive action or collection. It cannot be reactivated; starting again requires a new Time Goal, and its recorded Actual Blocks remain independent of its lifecycle.
_Avoid_: Paused goal, deleted goal

**Habit Period**:
The span over which a Habit is judged: one Task Occurrence's recurrence period for a scheduled Habit, or one quota period for a quota Habit. Its outcome is Met, Missed, Open while it has not ended, or Excused while its series is paused or not yet started, or, for a Checklist Item Habit, when that Task Occurrence has no Subtask for the item. A scheduled Habit Period is Met once its Task Occurrence has a Task Completion, whatever that completion's date; a Checklist Item Habit Period is Met once that Task Occurrence's Subtask for the item is checked, whenever it was checked. There is no late outcome.
_Avoid_: Streak day, check-in

**Blocked**:
A condition indicating that an incomplete Battle Plan Task cannot currently progress. It is not a completion status and is cleared when the task completes.
_Avoid_: Blocked status

**Ready to Plan**:
Day suggests unblocked Active Tasks and incomplete, unblocked Task Occurrences queued by recurring pre-planning. Search also finds unblocked To Do Tasks. Scheduling leaves work status unchanged. Active Tasks stay suggested until blocked, moved to To Do or completed. The stored ready_to_plan flag is used for recurring suggestions. Ordinary Tasks use status alone.

**Active Task**:

A Task selected for current work, whether started or not. The three work statuses are To Do (open), Active (in_progress) and Done (completed). Blocked is independent.
_Avoid_: Open status, unscheduled task

**Pending Ready to Plan Change**:
The latest, not-yet-confirmed choice to add or remove a Battle Plan Task from Ready to Plan. It is visible wherever readiness is shown, but a pending addition is not schedulable.
_Avoid_: Saved Ready to Plan state, disabled task

**Planned Block**:
An allocation of time intended for one primary item. It records the plan, not whether work occurred.
_Avoid_: Planned timebox, Task, appointment

**Actual Block**:
A record of time that occurred. It may link to a Planned Block or stand alone and is authoritative for actual time.
_Avoid_: Actual session, work session, completed block

**Google-linked Planned Block**:
A Planned Block imported from a Google Calendar event, whose name and scheduled interval are owned by Google while its Task Type, Supporting Note, and optional Battle Plan Task linkage belong to Timebox. It represents a commitment, not evidence of attendance.
_Avoid_: External-events lane, synced Task

**Calendar Import Conflict**:
An incoming Google event or schedule change that cannot become a Planned Block because its requested interval overlaps another Planned Block. A conflicting move replaces the old linked block with a pending notice showing the previous and requested times.
_Avoid_: Overlapping Planned Block, stale appointment

**Excluded Calendar Occurrence**:
A Google event occurrence explicitly left out of the Timebox plan until its scheduled interval changes. The exclusion applies to that occurrence, not its entire recurring series.
_Avoid_: Declined invitation, excluded series

**Untracked Gap**:
A stretch of at least 15 minutes on a Day with no Actual Block, lying after that Day's first Actual Block and before either the latest Actual Block's end or, on Today, the current instant. It is an invitation to record time, not recorded time; time before the Day's first Actual Block and time on future dates is never an Untracked Gap.
_Avoid_: Empty slot, missing time, idle time

**Block Duration**:
The whole-minute length of one Planned Block or Actual Block, from its start to its end. An Actual Block's duration covers its whole record even where it extends beyond the Day shown, and a running one counts up to now.
_Avoid_: Block length, elapsed time

**Running Time**:
How long the Current Activity has been running, from the running Actual Block's start to now, counted to the second. It is a live reading shown while tracking, not recorded time; recorded time is always expressed as Block Duration.
_Avoid_: Elapsed time, Block Duration, timer

**Task Completion**:
An explicit statement that no work remains for a Battle Plan Task. It is independent of recording or ending an Actual Block and is not inferred from Subtask checks. It is dated when the work was done, which may be earlier than when it was recorded.
_Avoid_: Time completion, session completion

**Assistant Conversation**:
A resumable sequence of submitted messages and Assistant response attempts, including incomplete attempts, displayed Assistant Cards, and proposals. Its retained record is distinct from the context used to generate a response.
_Avoid_: Temporary conversation, Assistant memory

**Assistant Card**:
A read-only view of Timebox data shown inside an Assistant Conversation, fixed as of the moment the Assistant read it rather than live. It is a Block Card, Task Type Card, or Task Card and never shows Supporting Notes or Task Descriptions; a response may show more than one.
_Avoid_: Plan card, widget, live view

**Block Card**:
An Assistant Card listing one calendar date's Planned Blocks, Actual Blocks, or both. It includes an Actual Block that crosses into or out of that date in full.
_Avoid_: Plan card, Day Card, Day snapshot

**Task Type Card**:
An Assistant Card of planned time, actual time, or both by Task Type over one date or a range of dates. Actual time in it divides between days exactly as in Trends.
_Avoid_: Range Card, Summary Card, Trends card

**Tracking Proposal**:
An Assistant-suggested change to Activity Tracking: tracking an activity from a given instant (optionally linked to a Battle Plan Task or adopting a Planned Block), stopping at a given instant, recording a closed past interval, or editing, splitting or deleting a recorded Actual Block. In confirmation mode it takes effect only when the user confirms it; in Review later mode only tracking and stopping can execute after the completed response. Whether it starts or switches is determined from the current activity at execution, not by the Assistant. A change to a recorded Actual Block applies only while that block is unchanged. It expires fifteen minutes after it is proposed. A response has at most one, alongside at most one task change proposal.
_Avoid_: Switch Proposal, tracking command, suggestion card

**Assistant Planning Proposal**:
A reviewable Planned Block, Google Calendar, Project, or Task Type change prepared in an Assistant Conversation. Explicit online confirmation applies the change against current saved data and records its outcome on the server.
_Avoid_: Tracking Proposal, automatic planning

**Habit, Goal or Setting Proposal**:
An Assistant-suggested change to Habits, Time Goals or settings: ticking or unticking Habit days, creating, retargeting, replacing or deleting a Time Goal, or changing the Reporting Time Zone or a device-local setting. It takes effect only when the user confirms it and expires fifteen minutes after it is proposed. Habit, Time Goal and Reporting Time Zone changes apply on the server all together or not at all, and become stale if what was reviewed has since changed; a device-local setting changes only on the device where it is confirmed.
_Avoid_: Settings command, habit check-in, Tracking Proposal

**Task Card**:
An Assistant Card listing saved Battle Plan Tasks and their details as of a particular read. Opening a Task shows its current details without changing the historical card; a Task Card is neither a proposed change nor confirmation that a change was saved.
_Avoid_: Live task list, task proposal, task receipt

### Surfaces

**Navigation Menu**:
The Android application's menu for opening its main screens, opened from More in the Shortcut Bar.
_Avoid_: Home, Navigate, Day

**Shortcut**:
A user-selected entry that opens a screen from the Shortcut Bar. Removing a Shortcut does not remove the screen or its data.
_Avoid_: Bookmark, pinned screen

**Shortcut Bar**:
Three ordered Shortcuts and a More button for opening the Navigation Menu.
_Avoid_: Bar preview

**Day**:
The surface for one calendar date's Planned Blocks and Actual Blocks. Day Planning and Day Review start from it.
_Avoid_: Today view, timeline page

**Chronicle**:
The retrospective surface for dates through Today with Planned Blocks, Actual Blocks, or Task Completion. On Android, Calendar (one month at a time) and Trends are separate destinations in the Navigation Menu. On web it contains Calendar and Trends.
_Avoid_: History, Analytics tab

**Trends**:
The Chronicle view that presents activity by Task Type over a selected preset or custom time frame. It describes activity without judging it against goals.
_Avoid_: Analytics, Insights, Reports

**Habits**:
The view that presents completion-based Habits across one Calendar Week at a time, judging activity against their recurrence. A Habit appears only in weeks where its series was active.
_Avoid_: Habit tracker, Streaks

**Tasks** (formerly Battle Plan):
The surface for Battle Plan Tasks and Projects. On Android, Recurring Tasks and Task Types have independent navigation destinations; Tasks retains a contextual link to Recurring Tasks. On web, Tasks also provides access to Recurring Task Series and Task Types management.
_Avoid_: Board, backlog

**Task Types**:
The management page for renaming, reparenting and deleting Task Types. On Android it is an independent destination under Organization; on web it is reached from Tasks.
_Avoid_: Types, Task types page

**Assistant**:
The AI assistant's conversations, proposals and tracking actions. Change History also covers work done outside the Assistant.
_Avoid_: Chat, AI tab

**Change History**:
An account's record of saved planner changes and Quick Tracking outcomes. All changes shows when a command was saved, its source and its effects together. A Battle Plan Task's history shows only entries that affected that Task.
_Avoid_: Activity log, conversation history

**Needs review**:
The part of Change History for unreviewed tracking receipts, Quick Tracking attempts that need attention and unreviewed external agent changes. Manual changes and proposals the user already confirmed do not require acknowledgement.
_Avoid_: Approval queue

**Review later**:
An optional Activity Tracking mode in which the Assistant records its best matching activity immediately and leaves an Execution Receipt for later inspection. Task and Subtask changes still require confirmation.
_Avoid_: Auto-confirm tasks, pending proposal

**Execution Receipt**:
The preserved original command and recorded result of an executed Assistant tracking action. It remains available in Change History after the activity is corrected.
_Avoid_: Tracking Proposal, draft

**Mark reviewed**:
Acknowledgement that the displayed change has been inspected. It leaves the change in All changes, does not execute or undo it, and does not prevent later corrections.
_Avoid_: Confirm action, approve execution
