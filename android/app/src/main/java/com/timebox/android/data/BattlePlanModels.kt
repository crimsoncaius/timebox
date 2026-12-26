package com.timebox.android.data

import com.timebox.android.data.remote.BattleTaskDto
import com.timebox.android.data.remote.BattleTaskListDto
import com.timebox.android.data.remote.DueReminderDto
import com.timebox.android.data.remote.PatchField
import com.timebox.android.data.remote.ProjectDto
import com.timebox.android.data.remote.RecurrencePreviewDto
import com.timebox.android.data.remote.RecurrenceWindowDto
import com.timebox.android.data.remote.RecurringChecklistItemDto
import com.timebox.android.data.remote.RecurringTaskLinkDto
import com.timebox.android.data.remote.RecurringPreplanningScheduleDto
import com.timebox.android.data.remote.RecurringPreplanningScheduleWriteDto
import com.timebox.android.data.remote.RecurringPreplanningSlotDto
import com.timebox.android.data.remote.RecurringPreplanningSlotWriteDto
import com.timebox.android.data.remote.RecurringPreplanningUnavailableSlotDto
import com.timebox.android.data.remote.RecurringTemplateDto
import com.timebox.android.data.remote.SubtaskDto
import java.time.Instant
import java.time.LocalDate

enum class TaskStatus(val wire: String) {
    Open("open"),
    InProgress("in_progress"),
    Blocked("blocked"),
    Completed("completed");

    companion object {
        fun fromWire(value: String): TaskStatus = entries.firstOrNull { it.wire == value }
            ?: throw IllegalArgumentException("Unknown task status: $value")
    }
}

enum class PriorityLevel(val wire: String) {
    Low("low"), Medium("medium"), High("high");

    companion object {
        fun fromWire(value: String): PriorityLevel = entries.firstOrNull { it.wire == value }
            ?: throw IllegalArgumentException("Unknown priority: $value")
    }
}

enum class TaskCollection(val wire: String) {
    Active("active"), Archived("archived"), Trash("trash")
}

enum class RecurrenceMode(val wire: String) {
    Scheduled("scheduled"), Quota("quota");

    companion object {
        fun fromWire(value: String): RecurrenceMode = entries.first { it.wire == value }
    }
}

enum class RecurrenceStatus(val wire: String) {
    Active("active"), Paused("paused"), Ended("ended");

    companion object {
        fun fromWire(value: String): RecurrenceStatus = entries.first { it.wire == value }
    }
}

enum class RecurrenceFrequency(val wire: String) {
    Daily("daily"), Weekly("weekly"), Monthly("monthly");

    companion object {
        fun fromWire(value: String): RecurrenceFrequency = entries.first { it.wire == value }
    }
}

data class Project(
    val id: Int,
    val name: String,
    val createdAt: Instant,
    val updatedAt: Instant,
)

data class BattleTask(
    val id: Int,
    val parentId: Int?,
    val parentTitle: String?,
    val projectId: Int?,
    val project: Project?,
    val taskTypeId: Int?,
    val taskType: TaskType?,
    val recurringTemplateId: Int?,
    val recurringTemplateTitle: String?,
    val occurrenceKey: String?,
    val recurrenceKind: String?,
    val quotaPeriodStart: LocalDate?,
    val quotaPeriodEnd: LocalDate?,
    val expectedSessions: Int?,
    val sessionIndex: Int?,
    val quotaCompleted: Int?,
    val title: String,
    val description: String,
    val readyToPlan: Boolean,
    /** True while the latest local Ready to Plan choice is not yet confirmed by the server. */
    val readinessPending: Boolean = false,
    /** Task-scoped recovery copy for a latest Ready to Plan choice that was not confirmed. */
    val readinessFailureMessage: String? = null,
    val status: TaskStatus,
    val completedAt: Instant? = null,
    val version: Int = 1,
    val urgency: PriorityLevel?,
    val importance: PriorityLevel?,
    val deadlineDate: LocalDate?,
    val deadlineAt: Instant?,
    val reminderAt: Instant?,
    val reminderDeliveredAt: Instant?,
    val position: Int,
    val archivedAt: Instant?,
    val deletedAt: Instant?,
    val createdAt: Instant,
    val updatedAt: Instant,
    val overdue: Boolean,
    val subtasks: List<Subtask>,
    val sessionTasks: List<BattleTask> = emptyList(),
    val plannedDates: List<LocalDate> = emptyList(),
    val isBlocked: Boolean = false,
    val blockingReason: String? = null,
    val outstandingOccurrenceCount: Int = 1,
    val reminderSkippedAt: Instant? = null,
    val completionPrecision: String? = null,
    val completionLocalDate: LocalDate? = null,
    val completionTimezone: String? = null,
    val localId: Int? = null,
) {
    val navigationId: Int get() = localId ?: id
}

internal fun List<BattleTask>.flattenBattleTasks(): List<BattleTask> =
    if (none { it.sessionTasks.isNotEmpty() }) this
    else buildList {
        for (task in this@flattenBattleTasks) {
            add(task)
            addAll(task.sessionTasks.flattenBattleTasks())
        }
    }

data class Subtask(
    val id: Int,
    val parentTaskId: Int,
    val title: String,
    val checked: Boolean,
    val effectivelyResolved: Boolean,
    val position: Int,
    val createdAt: Instant,
    val updatedAt: Instant,
)

/** Names a Session Task with its quota, since sessions share titles across quotas. */
val BattleTask.label: String get() = parentTitle?.takeIf(String::isNotBlank)?.let { "$it · $title" } ?: title

data class BattleTaskList(
    val items: List<BattleTask>,
    val timezone: String,
    val serverNow: Instant,
)

data class DueReminder(
    val id: Int,
    val title: String,
    val deadlineDate: LocalDate?,
    val deadlineAt: Instant?,
    val reminderAt: Instant,
)

data class RecurringChecklistItem(val id: Int, val title: String, val position: Int, val trackAsHabit: Boolean = false)
data class RecurringTaskLink(val id: Int, val title: String, val deadlineDate: LocalDate?, val overdue: Boolean)
data class RecurrenceWindow(val key: String, val start: LocalDate, val end: LocalDate)
data class RecurrencePreview(
    val upcoming: List<RecurrenceWindow>,
    val pastCycles: Int,
    val pastTasks: Int,
)
data class RecurringPreplanningSlot(
    val id: Int? = null,
    val key: String? = null,
    val position: Int = 0,
    val weekday: Int? = null,
    val startMinute: Int,
    val endMinute: Int,
)
data class RecurringPreplanningUnavailableSlot(
    val date: LocalDate,
    val slotKey: String,
    val startMinute: Int,
    val endMinute: Int,
    val taskId: Int? = null,
    val taskTitle: String? = null,
    val reason: String = "planned_block_overlap",
    val canAddToReady: Boolean = false,
)
data class RecurringPreplanningSchedule(
    val slots: List<RecurringPreplanningSlot>,
    val unavailableSlots: List<RecurringPreplanningUnavailableSlot> = emptyList(),
)

data class RecurringTemplate(
    val id: Int,
    val title: String,
    val description: String,
    val taskTypeId: Int?,
    val taskType: TaskType?,
    val mode: RecurrenceMode,
    val status: RecurrenceStatus,
    val frequency: RecurrenceFrequency,
    val interval: Int,
    val weekdays: List<Int>,
    val monthDay: Int?,
    val quotaCount: Int?,
    val startDate: LocalDate,
    val endDate: LocalDate?,
    val cycleLimit: Int?,
    val urgency: PriorityLevel?,
    val importance: PriorityLevel?,
    val pausedAt: Instant?,
    val endedAt: Instant?,
    val createdAt: Instant,
    val updatedAt: Instant,
    val checklistItems: List<RecurringChecklistItem>,
    val upcoming: List<RecurrenceWindow>,
    val currentTasks: List<RecurringTaskLink>,
    val cadence: String,
    val nextOccurrence: LocalDate?,
    val keepUnfinishedOverdue: Boolean = false,
    val preplanningSchedule: RecurringPreplanningSchedule? = null,
    val preplanningMode: String = if (preplanningSchedule == null) "none" else "planned_time",
    val trackAsHabit: Boolean = false,
) {
    /** Older servers let quotas store items. Keep them out of editors and Habit choices. */
    val scheduledChecklistItems: List<RecurringChecklistItem>
        get() = if (mode == RecurrenceMode.Scheduled) checklistItems else emptyList()
}

data class ProjectCreate(
    val name: String,
)

data class ProjectPatch(
    val name: PatchField<String> = PatchField.Absent,
)

data class BattleTaskCreate(
    val title: String,
    val description: String = "",
    val readyToPlan: Boolean = false,
    val status: TaskStatus = TaskStatus.Open,
    val projectId: Int? = null,
    val parentId: Int? = null,
    val taskTypeId: Int? = null,
    val typeCleared: Boolean = false,
    val pendingTypePath: String? = null,
    val urgency: PriorityLevel? = null,
    val importance: PriorityLevel? = null,
    val deadlineDate: LocalDate? = null,
    val deadlineAt: Instant? = null,
    val reminderAt: Instant? = null,
    val isBlocked: Boolean = false,
    val blockingReason: String? = null,
)

data class BattleTaskPatch(
    val title: PatchField<String> = PatchField.Absent,
    val description: PatchField<String> = PatchField.Absent,
    val readyToPlan: PatchField<Boolean> = PatchField.Absent,
    val status: PatchField<TaskStatus> = PatchField.Absent,
    val projectId: PatchField<Int> = PatchField.Absent,
    val taskTypeId: PatchField<Int> = PatchField.Absent,
    val urgency: PatchField<PriorityLevel> = PatchField.Absent,
    val importance: PatchField<PriorityLevel> = PatchField.Absent,
    val deadlineDate: PatchField<LocalDate> = PatchField.Absent,
    val deadlineAt: PatchField<Instant> = PatchField.Absent,
    val reminderAt: PatchField<Instant> = PatchField.Absent,
    val isBlocked: PatchField<Boolean> = PatchField.Absent,
    val blockingReason: PatchField<String> = PatchField.Absent,
)

data class TaskPlacement(val taskId: Int, val status: TaskStatus, val position: Int)

data class TaskCompletionResult(
    val task: BattleTask,
    val undoToken: String,
    val removedPlannedBlockIds: List<Int>,
)

data class RecurrenceRule(
    val mode: RecurrenceMode,
    val frequency: RecurrenceFrequency,
    val interval: Int = 1,
    val weekdays: List<Int> = emptyList(),
    val monthDay: Int? = null,
    val quotaCount: Int? = null,
    val startDate: LocalDate,
    val endDate: LocalDate? = null,
    val cycleLimit: Int? = null,
)

data class RecurringTemplateCreate(
    val title: String,
    val description: String = "",
    val taskTypeId: Int? = null,
    val typeCleared: Boolean = false,
    val pendingTypePath: String? = null,
    val urgency: PriorityLevel? = null,
    val importance: PriorityLevel? = null,
    val rule: RecurrenceRule,
    val checklistTitles: List<String> = emptyList(),
    val confirmBackfill: Boolean = false,
    val keepUnfinishedOverdue: Boolean = false,
    val trackAsHabit: Boolean = false,
    val preplanningSchedule: RecurringPreplanningSchedule? = null,
    val preplanningMode: String = if (preplanningSchedule == null) "none" else "planned_time",
    val creationId: String? = null,
)

data class RecurringTemplatePatch(
    val title: PatchField<String> = PatchField.Absent,
    val description: PatchField<String> = PatchField.Absent,
    val taskTypeId: PatchField<Int> = PatchField.Absent,
    val urgency: PatchField<PriorityLevel> = PatchField.Absent,
    val importance: PatchField<PriorityLevel> = PatchField.Absent,
    val frequency: PatchField<RecurrenceFrequency> = PatchField.Absent,
    val interval: PatchField<Int> = PatchField.Absent,
    val weekdays: PatchField<List<Int>> = PatchField.Absent,
    val monthDay: PatchField<Int> = PatchField.Absent,
    val quotaCount: PatchField<Int> = PatchField.Absent,
    val startDate: PatchField<LocalDate> = PatchField.Absent,
    val endDate: PatchField<LocalDate> = PatchField.Absent,
    val cycleLimit: PatchField<Int> = PatchField.Absent,
    val checklistTitles: PatchField<List<String>> = PatchField.Absent,
    val confirmBackfill: PatchField<Boolean> = PatchField.Absent,
    val keepUnfinishedOverdue: PatchField<Boolean> = PatchField.Absent,
    val trackAsHabit: PatchField<Boolean> = PatchField.Absent,
    /** The complete set of Checklist Items tracked as Habits. */
    val habitChecklistItemIds: PatchField<List<Int>> = PatchField.Absent,
    val trackChecklistItemId: PatchField<Int> = PatchField.Absent,
    val preplanningSchedule: PatchField<RecurringPreplanningSchedule> = PatchField.Absent,
    val preplanningMode: PatchField<String> = PatchField.Absent,
)

internal fun ProjectDto.toModel() = Project(
    id, name,
    parseInstant(createdAt), parseInstant(updatedAt),
)

internal fun BattleTaskDto.toModel(): BattleTask {
    val legacyStatus = TaskStatus.fromWire(status)
    return BattleTask(
        id = id, parentId = parentId, parentTitle = parentTitle, projectId = projectId,
        project = project?.toModel(), taskTypeId = taskTypeId, taskType = taskType?.toModel(),
        recurringTemplateId = recurringTemplateId, recurringTemplateTitle = recurringTemplateTitle,
        occurrenceKey = occurrenceKey, recurrenceKind = recurrenceKind,
        quotaPeriodStart = quotaPeriodStart?.let(LocalDate::parse),
        quotaPeriodEnd = quotaPeriodEnd?.let(LocalDate::parse), expectedSessions = expectedSessions,
        sessionIndex = sessionIndex, quotaCompleted = quotaCompleted, title = title,
        description = description, readyToPlan = readyToPlan,
        status = if (legacyStatus == TaskStatus.Blocked) TaskStatus.Open else legacyStatus,
        completedAt = completedAt?.let(::parseInstant), version = version,
        completionPrecision = completionPrecision, completionLocalDate = completionLocalDate?.let(LocalDate::parse), completionTimezone = completionTimezone,
        urgency = urgency?.let(PriorityLevel::fromWire), importance = importance?.let(PriorityLevel::fromWire),
        deadlineDate = deadlineDate?.let(LocalDate::parse), deadlineAt = deadlineAt?.let(::parseInstant),
        reminderAt = reminderAt?.let(::parseInstant), reminderDeliveredAt = reminderDeliveredAt?.let(::parseInstant),
        reminderSkippedAt = reminderSkippedAt?.let(::parseInstant),
        position = position, archivedAt = archivedAt?.let(::parseInstant), deletedAt = deletedAt?.let(::parseInstant),
        createdAt = parseInstant(createdAt), updatedAt = parseInstant(updatedAt), overdue = overdue,
        plannedDates = plannedDates.mapNotNull { value -> runCatching { LocalDate.parse(value) }.getOrNull() }
            .distinct().sorted(),
        subtasks = subtasks.map { it.toModel() },
        sessionTasks = sessionTasks.map { it.toModel() },
        isBlocked = isBlocked || legacyStatus == TaskStatus.Blocked,
        blockingReason = blockingReason,
        outstandingOccurrenceCount = outstandingOccurrenceCount,
    )
}

internal fun SubtaskDto.toModel() = Subtask(
    id = id,
    parentTaskId = parentTaskId,
    title = title,
    checked = checked,
    effectivelyResolved = effectivelyResolved,
    position = position,
    createdAt = parseInstant(createdAt),
    updatedAt = parseInstant(updatedAt),
)

internal fun BattleTaskListDto.toModel() = BattleTaskList(items.map { it.toModel() }, timezone, parseInstant(serverNowIso))
internal fun DueReminderDto.toModel() = DueReminder(id, title, deadlineDate?.let(LocalDate::parse), deadlineAt?.let(::parseInstant), parseInstant(reminderAt))
internal fun RecurrenceWindowDto.toModel() = RecurrenceWindow(key, LocalDate.parse(start), LocalDate.parse(end))
internal fun RecurrencePreviewDto.toModel() = RecurrencePreview(upcoming.map { it.toModel() }, pastCycles, pastTasks)
internal fun RecurringChecklistItemDto.toModel() = RecurringChecklistItem(id, title, position, trackAsHabit)
internal fun RecurringTaskLinkDto.toModel() = RecurringTaskLink(id, title, deadlineDate?.let(LocalDate::parse), overdue)
internal fun RecurringPreplanningSlotDto.toModel() = RecurringPreplanningSlot(
    id = id,
    key = key,
    position = position,
    weekday = weekday,
    startMinute = startMinute,
    endMinute = endMinute,
)
internal fun RecurringPreplanningUnavailableSlotDto.toModel() = RecurringPreplanningUnavailableSlot(
    date = LocalDate.parse(date),
    slotKey = slotKey,
    startMinute = startMinute,
    endMinute = endMinute,
    taskId = taskId,
    taskTitle = taskTitle,
    reason = reason,
    canAddToReady = canAddToReady,
)
internal fun RecurringPreplanningScheduleDto.toModel() = RecurringPreplanningSchedule(
    slots = slots.map { it.toModel() },
    unavailableSlots = unavailableSlots.map { it.toModel() },
)
internal fun RecurringPreplanningSchedule.toWriteDto() = RecurringPreplanningScheduleWriteDto(
    slots.map {
        RecurringPreplanningSlotWriteDto(
            weekday = it.weekday,
            startMinute = it.startMinute,
            endMinute = it.endMinute,
        )
    }
)
internal fun RecurringTemplateDto.toModel() = RecurringTemplate(
    id = id,
    title = title,
    description = description,
    taskTypeId = taskTypeId,
    taskType = taskType?.toModel(),
    mode = RecurrenceMode.fromWire(mode),
    status = RecurrenceStatus.fromWire(status),
    frequency = RecurrenceFrequency.fromWire(frequency),
    interval = interval,
    weekdays = weekdays,
    monthDay = monthDay,
    quotaCount = quotaCount,
    startDate = LocalDate.parse(startDate),
    endDate = endDate?.let(LocalDate::parse),
    cycleLimit = cycleLimit,
    urgency = urgency?.let(PriorityLevel::fromWire),
    importance = importance?.let(PriorityLevel::fromWire),
    pausedAt = pausedAt?.let(::parseInstant),
    endedAt = endedAt?.let(::parseInstant),
    createdAt = parseInstant(createdAt),
    updatedAt = parseInstant(updatedAt),
    checklistItems = checklistItems.map { it.toModel() },
    upcoming = upcoming.map { it.toModel() },
    currentTasks = currentTasks.map { it.toModel() },
    cadence = cadence,
    nextOccurrence = nextOccurrence?.let(LocalDate::parse),
    keepUnfinishedOverdue = keepUnfinishedOverdue,
    preplanningSchedule = preplanningSchedule?.toModel(),
    preplanningMode = preplanningMode ?: if (preplanningSchedule == null) "none" else "planned_time",
    trackAsHabit = trackAsHabit,
)

data class RoutineCalendarCompletion(val id: Int, val title: String, val date: LocalDate)
data class RoutineCalendar(
    val today: LocalDate,
    val month: java.time.YearMonth,
    val firstMonth: java.time.YearMonth?,
    val lastMonth: java.time.YearMonth?,
    val hasDates: Boolean,
    val upcoming: Set<LocalDate>,
    val completed: List<RoutineCalendarCompletion>,
)
internal fun com.timebox.android.data.remote.RoutineCalendarDto.toModel() = RoutineCalendar(
    LocalDate.parse(today), java.time.YearMonth.from(LocalDate.parse(month)),
    firstMonth?.let { java.time.YearMonth.from(LocalDate.parse(it)) },
    lastMonth?.let { java.time.YearMonth.from(LocalDate.parse(it)) }, hasDates,
    upcoming.map { LocalDate.parse(it) }.toSet(),
    completed.map { RoutineCalendarCompletion(it.id, it.title, LocalDate.parse(it.date)) },
)
