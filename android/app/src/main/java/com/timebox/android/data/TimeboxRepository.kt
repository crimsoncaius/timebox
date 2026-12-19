package com.timebox.android.data

import com.timebox.android.BuildConfig
import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.data.remote.ActualBlockCreateDto
import com.timebox.android.data.remote.ActualBlockPatchDto
import com.timebox.android.data.remote.ActualBlockStartDto
import com.timebox.android.data.remote.BattleTaskCreateDto
import com.timebox.android.data.remote.ChangeSource
import com.timebox.android.data.remote.PatchField
import com.timebox.android.data.remote.PlanningCommitDto
import com.timebox.android.data.remote.PlanningPlacementDto
import com.timebox.android.data.remote.ProjectCreateDto
import com.timebox.android.data.remote.RecurrenceRuleDto
import com.timebox.android.data.remote.ReminderClaimActionDto
import com.timebox.android.data.remote.ReminderClaimRequestDto
import com.timebox.android.data.remote.RecurringTemplateCreateDto
import com.timebox.android.data.remote.TaskTypeCreateDto
import com.timebox.android.data.remote.TaskIdsDto
import com.timebox.android.data.remote.TaskCompletionUndoDto
import com.timebox.android.data.remote.TaskPlacementDto
import com.timebox.android.data.remote.TaskReorderDto
import com.timebox.android.data.remote.TimeBlockCreateDto
import com.timebox.android.data.remote.TimeboxApi
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import retrofit2.HttpException
import java.io.IOException
import java.time.Instant
import java.time.LocalDate
import com.timebox.android.reminders.DailyReminderSettings
import com.timebox.android.reminders.PlannedBlockReminderSettings

/** Message shown when a call fails, plus whether retrying makes sense. */
data class ApiError(
    val message: String,
    val isAuth: Boolean = false,
    val isNetwork: Boolean = false,
    val statusCode: Int? = null,
    val code: ApiErrorCode? = null,
    val detail: ServerErrorDetail? = null,
)

enum class ApiErrorCode {
    BackfillConfirmationRequired,
    TaskTypeReferenceConflict,
    DuplicateProjectName,
    InvalidReminder,
    RestoreParentFirst,
    InvalidRecurrenceRule,
}

sealed interface ServerErrorDetail {
    data class Text(val value: String) : ServerErrorDetail
    data class Validation(val issues: List<ValidationIssue>) : ServerErrorDetail
    data class BackfillConfirmation(val pastCycles: Int, val pastTasks: Int) : ServerErrorDetail
    data class Unknown(val body: String?) : ServerErrorDetail
}

data class ValidationIssue(val location: List<String>, val message: String, val type: String?)

/**
 * Talks to the Timebox API. Online-only: nothing is cached, every read hits the
 * network and every failure surfaces as an [ApiError] the screen can render.
 */
class TimeboxRepository private constructor(
    private val preferences: AppPreferences?,
    private val fixedApi: TimeboxApi?,
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
    private val dayElapsedRealtime: () -> Long = android.os.SystemClock::elapsedRealtime,
) {

    /** Production hooks keep device-local reminder work synchronized without caching task data. */
    var onActiveTasksLoaded: (BattleTaskList) -> Unit = {}
    /** Refresh device reminders after a mutation without reloading the visible task. */
    var onTaskChanged: () -> Unit = {}
    var assistantTaskJournal: AssistantTaskJournal? = null
    internal var battlePlanSync: BattlePlanSync? = null
    private val taskParents = java.util.concurrent.ConcurrentHashMap<Int, Int>()
    val assistantTasksChanged = kotlinx.coroutines.flow.MutableSharedFlow<List<Int>>(extraBufferCapacity = 1)
    var onConnectionChanged: () -> Unit = {}

    constructor(preferences: AppPreferences) : this(preferences, null)

    internal constructor(preferences: AppPreferences, client: okhttp3.OkHttpClient) :
        this(preferences, ApiFactory.forAccount(com.timebox.android.BuildConfig.DEFAULT_BASE_URL, client))

    /**
     * Test seam for repository contract tests; production always uses [AppPreferences].
     * Pass a test dispatcher to keep calls on the test scheduler instead of real IO threads.
     */
    internal constructor(
        api: TimeboxApi,
        ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
        dayElapsedRealtime: () -> Long = android.os.SystemClock::elapsedRealtime,
    ) : this(null, api, ioDispatcher, dayElapsedRealtime)

    val settings: Flow<AppSettings> = preferences?.settings
        ?: flowOf(AppSettings(baseUrl = "http://localhost/", apiKey = "", darkTheme = null))
    private val accountConnection = fixedApi != null && preferences != null
    internal val accountApi get() = checkNotNull(fixedApi)
    internal val accountPartition get() = checkNotNull(preferences?.accountPartition)

    val battlePlanPreferences: Flow<BattlePlanPreferences> = preferences?.battlePlanPreferences
        ?: flowOf(BattlePlanPreferences())

    val dailyReminders: Flow<DailyReminderSettings> = preferences?.dailyReminders ?: flowOf(DailyReminderSettings())

    val lastMainDestination: Flow<String?> = preferences?.lastMainDestination ?: flowOf(null)

    suspend fun setLastMainDestination(route: String) { preferences?.setLastMainDestination(route) }

    val navigationShortcuts: Flow<List<String>?> = preferences?.navigationShortcuts ?: flowOf(null)

    suspend fun setNavigationShortcuts(routes: List<String>) = checkNotNull(preferences).setNavigationShortcuts(routes)

    suspend fun getActivity(): com.timebox.android.data.remote.ActivitySnapshotDto {
        val response = api().getActivity()
        return if (!accountConnection && response.reportingTimezoneInitialized == false) api().initializeReportingTimezone(
            com.timebox.android.data.remote.ReportingTimezoneDto(java.time.ZoneId.systemDefault().id)) else response
    }
    suspend fun setReportingTimezone(zone: String) = api().setReportingTimezone(com.timebox.android.data.remote.ReportingTimezoneDto(zone))
    suspend fun activityCommand(body: com.timebox.android.data.remote.ActivityCommandDto) = api().activityCommand(body)
    suspend fun planNow(body: com.timebox.android.data.remote.PlanNowRequestDto) = api().planNow(body)
    suspend fun undoPlanNow(id: String) = api().undoPlanNow(id)
    suspend fun activityEndpoint(): String = preferences?.settings?.first()?.baseUrl ?: "test"

    val plannedBlockReminders: Flow<PlannedBlockReminderSettings> =
        preferences?.plannedBlockReminders ?: flowOf(PlannedBlockReminderSettings())
    suspend fun setPlannedBlockReminders(value: PlannedBlockReminderSettings) {
        preferences?.setPlannedBlockReminders(value)
    }
    suspend fun setDailyReminders(value: DailyReminderSettings) {
        preferences?.setDailyReminders(value)
    }

    @Volatile
    private var cachedApiKey: String = ""

    @Volatile
    private var cachedBaseUrl: String? = null

    @Volatile
    private var api: TimeboxApi? = null

    private suspend fun api(): TimeboxApi {
        fixedApi?.let { return it }
        val preferences = checkNotNull(preferences)
        val current = preferences.settings.first()
        if (!current.isConfigured) {
            throw ApiErrorException(
                ApiError("No server address yet. Add one under Settings › Server.")
            )
        }
        cachedApiKey = current.apiKey
        val normalized = ApiFactory.normalizeBaseUrl(current.baseUrl)
        val existing = api
        if (existing != null && cachedBaseUrl == normalized) return existing
        // The key is read through a provider so rotating it does not rebuild the client.
        val created = ApiFactory.create(normalized) { cachedApiKey }
        api = created
        cachedBaseUrl = normalized
        return created
    }

    suspend fun getDay(date: LocalDate): Result<Day> = call { api().getDay(date.toString()).toModel(dayElapsedRealtime) }

    suspend fun changeHistory(
        before: Long? = null, taskId: Int? = null, needsReview: Boolean = false,
        source: ChangeSource? = null, oldestFirst: Boolean = false,
    ) = call {
        api().changeHistory(before, 50, taskId, true.takeIf { needsReview }, source?.wireName, "oldest".takeIf { oldestFirst })
    }

    suspend fun acknowledgeChange(id: Long) = call { api().acknowledgeChange(id) }

    suspend fun googleCalendar(date: String? = null) = api().googleCalendar(date)
    suspend fun googleCalendarAction(
        action: String,
        body: kotlinx.serialization.json.JsonObject = kotlinx.serialization.json.JsonObject(emptyMap()),
        moves: Boolean? = null,
    ) = api().googleCalendarAction(action, body, moves)

    suspend fun getDayPreview(date: LocalDate): Result<Day> =
        call { api().getDayPreview(date.toString()).toModel(dayElapsedRealtime) }

    suspend fun getDaySummary(date: LocalDate): Result<DaySummary> =
        call { api().getDaySummary(date.toString()).toModel() }

    suspend fun reportingToday(date: LocalDate): Result<LocalDate> = if (accountConnection) {
        call { LocalDate.parse(accountApi.plannerHealth().today) }
    } else getDaySummary(date).map { it.today }

    suspend fun chronicleMonth(month: String? = null): Result<ChronicleMonth> =
        call { api().chronicleMonth(month).toModel() }

    suspend fun trends(period: String, anchor: LocalDate?, start: LocalDate?, end: LocalDate?): Result<com.timebox.android.data.remote.TrendsDto> =
        call { api().trends(period, anchor?.toString(), start?.toString(), end?.toString()) }

    suspend fun listTaskTypes(): Result<List<TaskType>> =
        call { api().listTaskTypes().map { it.toModel() } }

    suspend fun recommendTaskType(name: String, pickerQuery: String = "", linkedTaskName: String = "", automatic: Boolean = false): com.timebox.android.data.remote.TaskTypeRecommendationDto =
        withContext(ioDispatcher) { api().recommendTaskType(com.timebox.android.data.remote.TaskTypeRecommendationRequest(automatic, name, pickerQuery, linkedTaskName)) }

    suspend fun createTaskType(name: String): Result<TaskType> =
        call { api().createTaskType(TaskTypeCreateDto(name)).toModel() }

    suspend fun renameTaskType(id: Int, name: String): Result<TaskType> =
        call { api().renameTaskType(id, TaskTypeCreateDto(name)).toModel() }

    suspend fun previewTaskTypeMerge(id: Int, targetId: Int): Result<com.timebox.android.data.remote.TaskTypeMergePreview> =
        call { api().previewTaskTypeMerge(id, com.timebox.android.data.remote.TaskTypeMergeRequest(targetId)) }

    suspend fun mergeTaskType(preview: com.timebox.android.data.remote.TaskTypeMergePreview): Result<com.timebox.android.data.remote.TaskTypeMergePreview> =
        call { api().mergeTaskType(preview.sourceId, com.timebox.android.data.remote.TaskTypeMergeRequest(preview.targetId, preview.previewToken)) }

    suspend fun deleteTaskType(
        id: Int,
        cascadeBlocks: Boolean = false,
        migrateBlocksTo: Int? = null,
        clearTaskReferences: Boolean = false,
        migrateGoalsTo: Int? = null,
        deleteGoals: Boolean = false,
    ): Result<Unit> = call {
        api().deleteTaskType(id, cascadeBlocks.takeIf { it }, migrateBlocksTo, clearTaskReferences, migrateGoalsTo, deleteGoals)
    }

    suspend fun createBlock(
        date: LocalDate,
        lane: Lane,
        taskTypeId: Int?,
        startMinute: Int,
        endMinute: Int,
        note: String?,
        taskId: Int? = null,
        name: String? = null,
        taskTypePath: String? = null,
    ): Result<Day> = call {
        api().createBlock(
            date.toString(),
            TimeBlockCreateDto(
                taskTypePath = taskTypePath,
                lane = lane.wire,
                taskTypeId = taskTypeId,
                taskId = taskId,
                name = name,
                note = note,
                startMinute = startMinute,
                endMinute = endMinute,
            ),
        ).toModel(dayElapsedRealtime)
    }

    suspend fun patchBlock(
        date: LocalDate,
        blockId: Int,
        taskTypeId: Int? = null,
        name: String? = null,
        note: String? = null,
        startMinute: Int? = null,
        endMinute: Int? = null,
        taskId: PatchField<Int> = PatchField.Absent,
    ): Result<Day> = call {
        api().patchBlock(
            date.toString(),
            blockId,
            timeBlockPatchBody(taskTypeId, taskId, name, note, startMinute, endMinute),
        ).toModel(dayElapsedRealtime)
    }

    suspend fun commitPlan(placements: List<PlanningCommitPlacement>): Result<List<Day>> = call {
        api().commitPlan(
            PlanningCommitDto(
                placements.map {
                    PlanningPlacementDto(
                        date = it.date.toString(),
                        taskId = it.taskId,
                        startMinute = it.startMinute,
                        endMinute = it.endMinute,
                    )
                }
            )
        ).days.map { it.toModel(dayElapsedRealtime) }
    }

    suspend fun listProjects(): Result<List<Project>> =
        call { api().listProjects().map { it.toModel() } }

    suspend fun reorderProjects(ids: List<Int>): Result<List<Project>> = call {
        api().reorderProjects(JsonObject(mapOf("project_ids" to JsonArray(ids.map { JsonPrimitive(it) })))).map { it.toModel() }
    }

    suspend fun createProject(request: ProjectCreate): Result<Project> = call {
        api().createProject(
            ProjectCreateDto(
                name = request.name,

            )
        ).toModel()
    }

    suspend fun patchProject(projectId: Int, patch: ProjectPatch): Result<Project> =
        call { api().patchProject(projectId, patch.toJson()).toModel() }

    suspend fun deleteProject(projectId: Int): Result<Unit> =
        call { api().deleteProject(projectId) }

    suspend fun listBattleTasks(
        collection: TaskCollection = TaskCollection.Active,
        planningDate: LocalDate? = null,
    ): Result<BattleTaskList> =
        call { api().listBattleTasks(collection.wire, planningDate?.toString()).toModel() }.also { result ->
            result.onSuccess { rememberBattleTaskParents(it.items) }
            if (collection == TaskCollection.Active) result.onSuccess(onActiveTasksLoaded)
        }

    internal fun rememberBattleTaskParents(tasks: List<BattleTask>) {
        tasks.flattenBattleTasks().forEach { task ->
            task.parentId?.let { taskParents[task.id] = it }
            task.subtasks.forEach { child -> taskParents[child.id] = task.id }
        }
    }

    suspend fun createBattleTask(request: BattleTaskCreate): Result<BattleTask> = taskCall(listOfNotNull(request.parentId)) {
        api().createBattleTask(
            BattleTaskCreateDto(
                title = request.title,
                description = request.description,
                readyToPlan = request.readyToPlan,
                status = request.status.wire,
                projectId = request.projectId,
                parentId = request.parentId,
                taskTypeId = taskTypeSelection(request.taskTypeId, request.typeCleared),
                taskTypePath = request.pendingTypePath,
                urgency = request.urgency?.wire,
                importance = request.importance?.wire,
                deadlineDate = request.deadlineDate?.toString(),
                deadlineAt = request.deadlineAt?.toString(),
                reminderAt = request.reminderAt?.toString(),
                isBlocked = request.isBlocked,
                blockingReason = request.blockingReason,
            )
        ).toModel().also { task -> task.parentId?.let { taskParents[task.id] = it } }
    }

    suspend fun patchBattleTask(taskId: Int, patch: BattleTaskPatch): Result<BattleTask> =
        taskCall(listOf(taskId)) { api().patchBattleTask(taskId, patch.toJson()).toModel() }.onSuccess { onTaskChanged() }

    suspend fun completeBattleTask(taskId: Int): Result<TaskCompletionResult> =
        taskCall(listOf(taskId, 0)) {
            api().completeBattleTask(taskId).let { response ->
                TaskCompletionResult(
                    response.task.toModel(),
                    response.undoToken,
                    response.removedPlannedBlockIds,
                )
            }
        }.onSuccess { onTaskChanged() }

    suspend fun checkSubtask(subtaskId: Int): Result<Subtask> =
        taskCall(listOf(subtaskId)) { api().checkSubtask(subtaskId).toModel() }

    suspend fun uncheckSubtask(subtaskId: Int): Result<Subtask> =
        taskCall(listOf(subtaskId)) { api().uncheckSubtask(subtaskId).toModel() }

    suspend fun reopenBattleTask(taskId: Int): Result<BattleTask> =
        taskCall(listOf(taskId)) { api().reopenBattleTask(taskId).toModel() }.onSuccess { onTaskChanged() }

    suspend fun undoBattleTaskCompletion(taskId: Int, undoToken: String): Result<BattleTask> =
        taskCall(listOf(taskId, 0)) { api().undoBattleTaskCompletion(taskId, TaskCompletionUndoDto(undoToken)).toModel() }.onSuccess { onTaskChanged() }

    suspend fun reorderBattleTasks(placements: List<TaskPlacement>): Result<Unit> = taskCall(placements.map { it.taskId }) {
        api().reorderBattleTasks(
            TaskReorderDto(placements.map { TaskPlacementDto(it.taskId, it.status.wire, it.position) })
        )
    }

    suspend fun archiveCompletedBattleTasks(taskIds: List<Int>): Result<Unit> =
        taskCall(taskIds) { api().archiveCompletedBattleTasks(TaskIdsDto(taskIds)) }

    suspend fun unarchiveBattleTask(taskId: Int): Result<Unit> =
        taskCall(listOf(taskId)) { api().unarchiveBattleTask(taskId) }

    suspend fun trashBattleTask(taskId: Int): Result<BattleTask> =
        taskCall(listOf(taskId)) { api().trashBattleTask(taskId).toModel() }

    suspend fun restoreBattleTask(taskId: Int): Result<Unit> =
        taskCall(listOf(taskId)) { api().restoreBattleTask(taskId) }

    suspend fun permanentlyDeleteBattleTask(taskId: Int): Result<Unit> =
        taskCall(listOf(taskId)) { api().permanentlyDeleteBattleTask(taskId) }

    suspend fun listDueReminders(): Result<List<DueReminder>> =
        call { api().listDueReminders().map { it.toModel() } }

    suspend fun claimReminder(taskId: Int, reminderAt: Instant): Result<String> =
        call { api().claimReminder(taskId, ReminderClaimRequestDto(reminderAt.toString())).token }

    suspend fun acknowledgeReminder(taskId: Int, reminderAt: Instant, token: String): Result<Unit> =
        call { api().acknowledgeReminder(taskId, ReminderClaimActionDto(reminderAt.toString(), token)) }

    suspend fun releaseReminder(taskId: Int, reminderAt: Instant, token: String): Result<Unit> =
        call { api().releaseReminder(taskId, ReminderClaimActionDto(reminderAt.toString(), token)) }

    suspend fun previewRecurrence(rule: RecurrenceRule): Result<RecurrencePreview> =
        call { api().previewRecurrence(rule.toDto()).toModel() }

    suspend fun listRecurringTemplates(status: RecurrenceStatus): Result<List<RecurringTemplate>> =
        call { api().listRecurringTemplates(status.wire).map { it.toModel() } }

    suspend fun createRecurringTemplate(request: RecurringTemplateCreate): Result<RecurringTemplate> = call {
        val rule = request.rule
        api().createRecurringTemplate(
            RecurringTemplateCreateDto(
                title = request.title,
                description = request.description,
                taskTypeId = taskTypeSelection(request.taskTypeId, request.typeCleared),
                taskTypePath = request.pendingTypePath,
                urgency = request.urgency?.wire,
                importance = request.importance?.wire,
                mode = rule.mode.wire,
                frequency = rule.frequency.wire,
                interval = rule.interval,
                weekdays = rule.weekdays,
                monthDay = rule.monthDay,
                quotaCount = rule.quotaCount,
                startDate = rule.startDate.toString(),
                endDate = rule.endDate?.toString(),
                cycleLimit = rule.cycleLimit,
                checklistTitles = request.checklistTitles,
                confirmBackfill = request.confirmBackfill,
                keepUnfinishedOverdue = request.keepUnfinishedOverdue,
                trackAsHabit = request.trackAsHabit,
                preplanningSchedule = request.preplanningSchedule?.toWriteDto(),
                preplanningMode = request.preplanningMode,
            )
        ).toModel()
    }

    suspend fun habitsWeek(week: LocalDate?): Result<HabitsWeek> =
        call { api().habitsWeek(week?.toString()).toModel() }

    suspend fun timeGoals(week: LocalDate?): Result<TimeGoalsWeek> =
        call { api().timeGoals(week?.toString()).toModel() }

    suspend fun timeGoalPeriod(id: Int, anchor: LocalDate, week: LocalDate): Result<TimeGoal> =
        call { api().timeGoalPeriod(id, anchor.toString(), week.toString()).toModel() }

    suspend fun createTimeGoal(body: com.timebox.android.data.remote.TimeGoalWriteDto): Result<TimeGoal> =
        call { api().createTimeGoal(body).toModel() }

    suspend fun replaceTimeGoal(id: Int, body: com.timebox.android.data.remote.TimeGoalWriteDto): Result<TimeGoal> =
        call { api().replaceTimeGoal(id, body).toModel() }

    suspend fun changeTimeGoalTarget(id: Int, minutes: Int): Result<Unit> =
        call { api().changeTimeGoalTarget(id, com.timebox.android.data.remote.TimeGoalTargetDto(minutes)) }

    suspend fun deleteTimeGoal(id: Int): Result<Unit> = call { api().deleteTimeGoal(id) }

    suspend fun tickHabit(templateId: Int, day: LocalDate): Result<HabitsWeek> =
        call { api().tickHabit(templateId, day.toString()).toModel() }

    suspend fun untickHabit(templateId: Int, day: LocalDate): Result<HabitsWeek> =
        call { api().untickHabit(templateId, day.toString()).toModel() }

    suspend fun tickHabitItem(templateId: Int, itemId: Int, day: LocalDate): Result<HabitsWeek> =
        call { api().tickHabitItem(templateId, itemId, day.toString()).toModel() }

    suspend fun untickHabitItem(templateId: Int, itemId: Int, day: LocalDate): Result<HabitsWeek> =
        call { api().untickHabitItem(templateId, itemId, day.toString()).toModel() }

    suspend fun getRoutineCalendar(templateId: Int, month: java.time.YearMonth?): Result<RoutineCalendar> =
        call { api().getRoutineCalendar(templateId, month?.atDay(1)?.toString()).toModel() }

    suspend fun getRecurringTemplate(templateId: Int): Result<RecurringTemplate> =
        call { api().getRecurringTemplate(templateId).toModel() }

    suspend fun patchRecurringTemplate(
        templateId: Int,
        patch: RecurringTemplatePatch,
    ): Result<RecurringTemplate> =
        call { api().patchRecurringTemplate(templateId, patch.toJson()).toModel() }

    suspend fun pauseRecurringTemplate(templateId: Int): Result<RecurringTemplate> =
        call { api().pauseRecurringTemplate(templateId).toModel() }

    suspend fun resumeRecurringTemplate(templateId: Int): Result<RecurringTemplate> =
        call { api().resumeRecurringTemplate(templateId).toModel() }

    suspend fun endRecurringTemplate(templateId: Int): Result<RecurringTemplate> =
        call { api().endRecurringTemplate(templateId).toModel() }

    suspend fun deleteRecurringTemplate(templateId: Int): Result<Unit> =
        call { api().deleteRecurringTemplate(templateId) }

    suspend fun deleteBlock(date: LocalDate, blockId: Int): Result<Day> =
        call { api().deleteBlock(date.toString(), blockId).toModel(dayElapsedRealtime) }

    suspend fun startActualBlock(
        taskTypeId: Int? = null,
        taskId: Int? = null,
        name: String? = null,
        note: String? = null,
        plannedBlockId: Int? = null,
        startAt: Instant? = null,
    ): Result<ActualBlock> = call {
        api().startActualBlock(
            ActualBlockStartDto(
                taskTypeId = taskTypeId,
                taskId = taskId,
                note = note,
                plannedBlockId = plannedBlockId,
                startAt = startAt?.toString(),
                name = name,
            )
        ).toModel()
    }

    suspend fun createActualBlock(
        startAt: Instant,
        endAt: Instant,
        taskTypeId: Int? = null,
        taskId: Int? = null,
        name: String? = null,
        note: String? = null,
        plannedBlockId: Int? = null,
    ): Result<ActualBlock> = call {
        api().createActualBlock(
            ActualBlockCreateDto(
                taskTypeId = taskTypeId,
                taskId = taskId,
                name = name,
                note = note,
                plannedBlockId = plannedBlockId,
                startAt = startAt.toString(),
                endAt = endAt.toString(),
            )
        ).toModel()
    }

    suspend fun getActualBlock(actualBlockId: Int): Result<ActualBlock> =
        call { api().getActualBlock(actualBlockId).toModel() }

    suspend fun getActiveActualBlock(): Result<ActualBlock?> =
        call { api().getActiveActualBlock()?.toModel() }

    suspend fun patchActualBlock(
        actualBlockId: Int,
        startAt: Instant? = null,
        endAt: Instant? = null,
        taskTypeId: Int? = null,
        taskId: Int? = null,
        name: String? = null,
        note: String? = null,
    ): Result<ActualBlock> = call {
        api().patchActualBlock(
            actualBlockId,
            ActualBlockPatchDto(
                taskTypeId = taskTypeId,
                taskId = taskId,
                name = name,
                note = note,
                startAt = startAt?.toString(),
                endAt = endAt?.toString(),
            )
        ).toModel()
    }

    suspend fun finishActualBlock(actualBlockId: Int): Result<ActualBlock> =
        call { api().finishActualBlock(actualBlockId).toModel() }

    suspend fun deleteActualBlock(actualBlockId: Int): Result<Unit> =
        call { api().deleteActualBlock(actualBlockId) }

    suspend fun recordPlanned(id: Int, preview: com.timebox.android.data.remote.PlannedRecordingDto? = null) = call {
        api().recordPlanned(id, com.timebox.android.data.remote.PlannedRecordingRequest(preview?.endAt, preview?.fingerprint))
    }

    suspend fun undoRecordPlanned(id: Int, token: String): Result<Unit> = call {
        api().undoRecordPlanned(id, com.timebox.android.data.remote.RecordingUndoRequest(token))
    }

    suspend fun setConnection(baseUrl: String, apiKey: String) {
        check(!accountConnection) { "This server address is fixed." }
        taskParents.clear()
        checkNotNull(preferences).setConnection(baseUrl, apiKey)
        cachedApiKey = apiKey.trim()
        // Force the next call to rebuild against the new host.
        api = null
        cachedBaseUrl = null
        onConnectionChanged()
    }

    /** Read-only probe against the entered values; never changes this installation's connection. */
    suspend fun testConnection(baseUrl: String, apiKey: String): Result<Unit> = call {
        check(!accountConnection) { "This server address is fixed." }
        ApiFactory.create(ApiFactory.validatedBaseUrl(baseUrl)) { apiKey.trim() }.listTaskTypes()
        Unit
    }

    suspend fun setDarkTheme(dark: Boolean) = checkNotNull(preferences).setDarkTheme(dark)

    suspend fun setBattlePlanView(view: BattlePlanPreferences) =
        preferences?.setBattlePlanView(view) ?: Unit

    private suspend fun <T> taskCall(ids: Collection<Int>, block: suspend () -> T): Result<T> = call {
        val journal = assistantTaskJournal
        if (journal == null) block() else journal.write(settings.first().assistantIdentity(), ids + ids.mapNotNull(taskParents::get), block)
    }.onSuccess { battlePlanSync?.requestSnapshot() }

    private suspend fun <T> call(block: suspend () -> T): Result<T> = withContext(ioDispatcher) {
        try {
            Result.success(block())
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: ApiErrorException) {
            Result.failure(e)
        } catch (e: HttpException) {
            Result.failure(e.toApiErrorException())
        } catch (e: IOException) {
            Result.failure(
                ApiErrorException(
                    ApiError(
                        message = "Cannot reach the Timebox API. Check the server address in Settings.",
                        isNetwork = true,
                    )
                )
            )
        } catch (e: Exception) {
            Result.failure(
                ApiErrorException(ApiError(e.message ?: "Something went wrong."))
            )
        }
    }
}

/** Carries an [ApiError] through `Result.failure`. */
class ApiErrorException(val error: ApiError) : Exception(error.message)

val Throwable.apiError: ApiError
    get() = (this as? ApiErrorException)?.error ?: ApiError(message ?: "Something went wrong.")

internal fun HttpException.toApiErrorException(): ApiErrorException {
    val body = runCatching { response()?.errorBody()?.string() }.getOrNull()
    return apiErrorException(code(), body)
}

internal fun apiErrorException(statusCode: Int, body: String?): ApiErrorException {
    val detailElement = body?.let {
        runCatching { ApiFactory.json.parseToJsonElement(it).jsonObject["detail"] }.getOrNull()
    }
    val detail = detailElement.toServerErrorDetail(body)
    val detailMessage = when (detail) {
        is ServerErrorDetail.Text -> detail.value
        is ServerErrorDetail.Validation -> detail.issues.joinToString("; ") { it.message }.ifBlank { null }
        is ServerErrorDetail.BackfillConfirmation ->
            "This recurrence would create ${detail.pastTasks} past tasks across ${detail.pastCycles} cycles."
        is ServerErrorDetail.Unknown, null -> null
    }
    val code = detectErrorCode(detailElement, detailMessage)
    val message = when (statusCode) {
        401 -> if (BuildConfig.MULTI_USER) "Sign in to Timebox again." else "This server needs an API key. Add it in Settings."
        403 -> if (BuildConfig.MULTI_USER) "Sign in to Timebox again." else "The API key was rejected. Check it in Settings."
        428 -> "Sign out and sign in again before making this change."
        404 -> detailMessage ?: "Not found."
        409 -> detailMessage ?: "That conflicts with existing data."
        422 -> detailMessage ?: "The server rejected that change."
        else -> detailMessage ?: "Server error ($statusCode)."
    }
    return ApiErrorException(
        ApiError(
            message = message,
            isAuth = statusCode == 401 || statusCode == 403,
            statusCode = statusCode,
            code = code,
            detail = detail,
        )
    )
}

private fun JsonElement?.toServerErrorDetail(rawBody: String?): ServerErrorDetail? = when (this) {
    null -> if (rawBody == null) null else ServerErrorDetail.Unknown(rawBody)
    is JsonPrimitive -> contentOrNull?.let(ServerErrorDetail::Text) ?: ServerErrorDetail.Unknown(rawBody)
    is JsonArray -> ServerErrorDetail.Validation(mapNotNull { element ->
        val item = element as? JsonObject ?: return@mapNotNull null
        val location = item["loc"]?.jsonArray?.mapNotNull { it.jsonPrimitive.contentOrNull }.orEmpty()
        val message = item["msg"]?.jsonPrimitive?.contentOrNull ?: return@mapNotNull null
        ValidationIssue(location, message, item["type"]?.jsonPrimitive?.contentOrNull)
    })
    is JsonObject -> {
        if (this["code"]?.jsonPrimitive?.contentOrNull == "backfill_confirmation_required") {
            ServerErrorDetail.BackfillConfirmation(
                pastCycles = this["past_cycles"]?.jsonPrimitive?.intOrNull ?: 0,
                pastTasks = this["past_tasks"]?.jsonPrimitive?.intOrNull ?: 0,
            )
        } else {
            ServerErrorDetail.Unknown(rawBody)
        }
    }
}

private fun detectErrorCode(detail: JsonElement?, message: String?): ApiErrorCode? {
    if ((detail as? JsonObject)?.get("code")?.jsonPrimitive?.contentOrNull == "backfill_confirmation_required") {
        return ApiErrorCode.BackfillConfirmationRequired
    }
    val normalized = message.orEmpty().lowercase()
    return when {
        "task type is still used" in normalized -> ApiErrorCode.TaskTypeReferenceConflict
        "project" in normalized && ("already exists" in normalized || "unique" in normalized) -> ApiErrorCode.DuplicateProjectName
        "reminder" in normalized && ("deadline" in normalized || "earlier" in normalized) -> ApiErrorCode.InvalidReminder
        "parent" in normalized && "restore" in normalized -> ApiErrorCode.RestoreParentFirst
        "recurrence" in normalized || "quota" in normalized || "weekday" in normalized ||
            "interval" in normalized || "cycle" in normalized || "month day" in normalized ||
            "end date" in normalized || "scheduled" in normalized -> ApiErrorCode.InvalidRecurrenceRule
        else -> null
    }
}

private fun RecurrenceRule.toDto() = RecurrenceRuleDto(
    mode = mode.wire,
    frequency = frequency.wire,
    interval = interval,
    weekdays = weekdays,
    monthDay = monthDay,
    quotaCount = quotaCount,
    startDate = startDate.toString(),
    endDate = endDate?.toString(),
    cycleLimit = cycleLimit,
)

internal fun taskTypeSelection(id: Int?, cleared: Boolean) = when {
    id != null -> kotlinx.serialization.json.JsonPrimitive(id)
    cleared -> kotlinx.serialization.json.JsonNull
    else -> null
}
