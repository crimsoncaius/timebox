package com.timebox.android.data

import com.timebox.android.BuildConfig
import com.timebox.android.data.remote.SubtaskCheckDto
import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.data.remote.ActualBlockCreateDto
import com.timebox.android.data.remote.ActualBlockDto
import com.timebox.android.data.remote.ActualBlockPatchDto
import com.timebox.android.data.remote.ActualBlockStartDto
import com.timebox.android.data.remote.BattleTaskCreateDto
import com.timebox.android.data.remote.ChangeSource
import com.timebox.android.data.remote.CurrentDescriptionPatchDto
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
 * Account builds can project planner edits locally. Other calls retain the online API contract.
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
    internal var trackingState: () -> ActivityUiState = { ActivityUiState() }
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

    suspend fun chatGPTPlan() = if (accountConnection) null else api().chatGPTPlan().takeIf { it.enabled }

    suspend fun selectChatGPTModel(slug: String): com.timebox.android.data.remote.ChatGPTPlan {
        check(!accountConnection)
        return api().selectChatGPTModel(mapOf("model" to slug))
    }

    suspend fun getActivity(): com.timebox.android.data.remote.ActivitySnapshotDto {
        val response = api().getActivity()
        return if (!accountConnection && response.reportingTimezoneInitialized == false) api().initializeReportingTimezone(
            com.timebox.android.data.remote.ReportingTimezoneDto(java.time.ZoneId.systemDefault().id)) else response
    }
    suspend fun setReportingTimezone(zone: String) = confirmedChange { api().setReportingTimezone(com.timebox.android.data.remote.ReportingTimezoneDto(zone)) }
    internal suspend fun getWorkouts() = api().workouts()
    internal suspend fun changeWorkouts(command: JsonObject) = api().workout(command)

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

    internal fun cachedDay(date: LocalDate): Day? = battlePlanSync?.view?.value?.days?.get(date.toString())?.toModel(dayElapsedRealtime)
    private fun planner(date: LocalDate, id: Int? = null) = battlePlanSync?.takeIf {
        date.toString() in it.view.value.days && id !in it.view.value.onlineBlocks
    }
    suspend fun getDay(date: LocalDate): Result<Day> = call { cachedDay(date) ?: api().getDay(date.toString()).toModel(dayElapsedRealtime) }

    suspend fun changeHistory(
        before: Long? = null, taskId: Int? = null, needsReview: Boolean = false,
        source: ChangeSource? = null, oldestFirst: Boolean = false, status: String? = null,
    ) = call {
        api().changeHistory(before, 50, taskId, true.takeIf { needsReview }, source?.wireName, "oldest".takeIf { oldestFirst }, status)
    }

    suspend fun acknowledgeChange(id: Long) = call { api().acknowledgeChange(id) }

    suspend fun googleCalendar(date: String? = null) = api().googleCalendar(date)
    suspend fun googleCalendarAction(
        action: String,
        body: kotlinx.serialization.json.JsonObject = kotlinx.serialization.json.JsonObject(emptyMap()),
        moves: Boolean? = null,
    ) = confirmedChange { api().googleCalendarAction(action, body, moves) }

    suspend fun getDayPreview(date: LocalDate): Result<Day> =
        call { cachedDay(date) ?: api().getDayPreview(date.toString()).toModel(dayElapsedRealtime) }

    suspend fun getDaySummary(date: LocalDate): Result<DaySummary> =
        call { api().getDaySummary(date.toString()).toModel() }

    suspend fun reportingToday(date: LocalDate): Result<LocalDate> = if (accountConnection) {
        call { cachedDay(date)?.today ?: LocalDate.parse(accountApi.plannerHealth().today) }
    } else getDaySummary(date).map { it.today }

    suspend fun chronicleMonth(month: String? = null): Result<ChronicleMonth> =
        call { api().chronicleMonth(month).toModel() }

    suspend fun trends(period: String, anchor: LocalDate?, start: LocalDate?, end: LocalDate?): Result<com.timebox.android.data.remote.TrendsDto> =
        call { api().trends(period, anchor?.toString(), start?.toString(), end?.toString()) }

    suspend fun listTaskTypes(): Result<List<TaskType>> =
        call { battlePlanSync?.view?.value?.takeIf { it.tasks != null }?.taskTypes
            ?: api().listTaskTypes().map { it.toModel() } }

    internal suspend fun taskTypeUsage(): Result<List<TaskType>> = call { api().listTaskTypes().map { it.toModel() } }

    suspend fun recommendTaskType(name: String, pickerQuery: String = "", linkedTaskName: String = "", automatic: Boolean = false): com.timebox.android.data.remote.TaskTypeRecommendationDto =
        withContext(ioDispatcher) { api().recommendTaskType(com.timebox.android.data.remote.TaskTypeRecommendationRequest(automatic, name, pickerQuery, linkedTaskName)) }

    suspend fun createTaskType(name: String): Result<TaskType> =
        battlePlanSync?.changeType(name) ?: call { api().createTaskType(TaskTypeCreateDto(name)).toModel() }

    suspend fun renameTaskType(id: Int, name: String, observedName: String? = null): Result<TaskType> =
        battlePlanSync?.changeType(name, id, observedName) ?: call { api().renameTaskType(id, TaskTypeCreateDto(name)).toModel() }

    suspend fun previewTaskTypeMerge(id: Int, targetId: Int): Result<com.timebox.android.data.remote.TaskTypeMergePreview> =
        call { api().previewTaskTypeMerge(id, com.timebox.android.data.remote.TaskTypeMergeRequest(targetId)) }

    suspend fun mergeTaskType(preview: com.timebox.android.data.remote.TaskTypeMergePreview): Result<com.timebox.android.data.remote.TaskTypeMergePreview> =
        onlineChange { api().mergeTaskType(preview.sourceId, com.timebox.android.data.remote.TaskTypeMergeRequest(preview.targetId, preview.previewToken)) }

    suspend fun previewTaskTypeDeletion(id: Int) = call { api().previewTaskTypeDeletion(id) }

    suspend fun deleteTaskType(
        preview: com.timebox.android.data.remote.TaskTypeDeletePreview,
        migrateTo: Int?,
    ): Result<Unit> = onlineChange {
        val type = preview.taskType
        api().deleteTaskType(
            type.id, preview.previewToken,
            cascadeBlocks = true.takeIf { migrateTo == null && type.usageCount > 0 },
            migrateBlocksTo = migrateTo.takeIf { type.usageCount > 0 },
            clearTaskReferences = type.taskUsageCount > 0 || type.recurringTemplateUsageCount > 0,
            migrateGoalsTo = migrateTo.takeIf { type.timeGoalUsageCount > 0 },
            deleteGoals = migrateTo == null && type.timeGoalUsageCount > 0,
        )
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
        val body = TimeBlockCreateDto(
            taskTypePath = taskTypePath,
            lane = lane.wire,
            taskTypeId = taskTypeId,
            taskId = taskId,
            name = name,
            note = note,
            startMinute = startMinute,
            endMinute = endMinute,
        )
        planner(date)?.takeIf { lane == Lane.Planned }?.let {
            it.action("block_create",body.fields(),date=date.toString()).getOrThrow()
            return@call checkNotNull(cachedDay(date))
        }
        val created = if (lane == Lane.Planned) confirmedChange { api().createBlock(date.toString(), body) }
            else api().createBlock(date.toString(), body)
        created.toModel(dayElapsedRealtime)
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
        val patch = timeBlockPatchBody(taskTypeId, taskId, name, note, startMinute, endMinute)
        planner(date, blockId)?.let {
            it.action("block_edit", patch, blockId, date.toString()).getOrThrow()
            return@call checkNotNull(cachedDay(date))
        }
        confirmedChange { api().patchBlock(date.toString(), blockId, patch) }.toModel(dayElapsedRealtime)
    }

    /**
     * Saves a Planned Block as one exact interval, which may cross midnight. Planner sync queues
     * only grid edits, so this needs the server; the snapshot that follows lists the block as online.
     */
    suspend fun patchBlockInterval(date: LocalDate, blockId: Int, startAt: Instant, endAt: Instant): Result<Day> = call {
        confirmedChange { api().patchBlock(date.toString(), blockId, timeBlockIntervalBody(startAt, endAt)) }.toModel(dayElapsedRealtime)
    }

    suspend fun commitPlan(placements: List<PlanningCommitPlacement>): Result<List<Day>> = call {
        val body = PlanningCommitDto(
            placements.map {
                PlanningPlacementDto(
                    date = it.date.toString(),
                    taskId = it.taskId,
                    startMinute = it.startMinute,
                    endMinute = it.endMinute,
                )
            }
        )
        val dates = placements.map { it.date }.distinct()
        battlePlanSync?.takeIf { dates.all { d -> planner(d) != null } }?.let {
            it.action("plan",body.fields()).getOrThrow()
            return@call dates.map { d -> checkNotNull(cachedDay(d)) }
        }
        confirmedChange { api().commitPlan(body) }.days.map { it.toModel(dayElapsedRealtime) }
    }

    suspend fun listProjects(): Result<List<Project>> =
        call { battlePlanSync?.view?.value?.takeIf { it.tasks != null }?.projects ?: api().listProjects().map { it.toModel() } }

    suspend fun reorderProjects(ids: List<Int>): Result<List<Project>> = call {
        battlePlanSync?.let {
            it.action("project_order", JsonObject(mapOf("ids" to JsonArray(ids.map(::JsonPrimitive))))).getOrThrow()
            return@call it.view.value.projects
        }
        api().reorderProjects(JsonObject(mapOf("project_ids" to JsonArray(ids.map { JsonPrimitive(it) })))).map { it.toModel() }
    }

    suspend fun createProject(request: ProjectCreate): Result<Project> = call {
        battlePlanSync?.let {
            val id = it.action("project_create",ProjectCreateDto(request.name).fields()).getOrThrow()
            return@call it.view.value.projects.first { p -> p.id == (it.view.value.ids[id] ?: id) }
        }
        api().createProject(ProjectCreateDto(request.name)).toModel()
    }

    suspend fun patchProject(projectId: Int, patch: ProjectPatch): Result<Project> =
        call {
            battlePlanSync?.let {
                it.action("project_edit",patch.toJson(),projectId).getOrThrow()
                return@call it.view.value.projects.first { p -> p.id == (it.view.value.ids[projectId] ?: projectId) }
            }
            api().patchProject(projectId, patch.toJson()).toModel()
        }

    suspend fun deleteProject(projectId: Int): Result<Unit> =
        onlineChange { api().deleteProject(projectId) }

    suspend fun listBattleTasks(
        collection: TaskCollection = TaskCollection.Active,
        planningDate: LocalDate? = null,
    ): Result<BattleTaskList> =
        call {
            val sync = battlePlanSync
            // A large encrypted window can still be loading when Day opens.
            // Join that local read before requesting the whole dated Task list.
            if (collection == TaskCollection.Active && sync != null && sync.view.value.tasks == null) {
                sync.restore()
            }
            val view = sync?.view?.value
            val list = view?.tasks
            if (collection == TaskCollection.Active && list != null) {
                if (planningDate == null) return@call list
                view.recurring[planningDate.toString()]?.let { recurring ->
                    return@call list.copy(items=(list.items.filter { it.recurringTemplateId == null } + recurring.map { it.toModel() }).sortedBy { it.position })
                }
            }
            api().listBattleTasks(collection.wire, planningDate?.toString()).toModel()
        }.also { result ->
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
            request.toDto()
        ).toModel().also { task -> task.parentId?.let { taskParents[task.id] = it } }
    }

    internal fun syncedTask(id: Int): BattleTask? {
        val view = battlePlanSync?.view?.value?.takeIf { it.days.isNotEmpty() } ?: return null
        return view.tasks?.items?.find { it.id == (view.ids[id] ?: id) && it.recurringTemplateId == null && it.recurrenceKind == null }
    }

    private suspend fun localTransition(id: Int, kind: String, data: JsonObject, operation: String = java.util.UUID.randomUUID().toString()) = call {
        checkNotNull(battlePlanSync).action(kind,data,id,operation=operation).getOrThrow()
        checkNotNull(syncedTask(id))
    }

    suspend fun patchBattleTask(taskId: Int, patch: BattleTaskPatch): Result<BattleTask> =
        if (syncedTask(taskId) != null) localTransition(taskId,"edit",patch.toJson())
        else taskCall(listOf(taskId)) { api().patchBattleTask(taskId, patch.toJson()).toModel() }.onSuccess { onTaskChanged() }

    // A Notes save is conditional on both the running activity and the text
    // the user saw. Do not rebase it into a general, queued Task edit.
    suspend fun updateCurrentDescription(
        activity: ActualBlockDto, expected: String, description: String,
    ): Result<Unit> {
        val taskId = requireNotNull(activity.taskId)
        return taskCall(listOf(taskId)) {
            val tracking = trackingState()
            check(!tracking.pending && (tracking.snapshot == null || tracking.snapshot.current?.matchesNotesTarget(activity) == true)) {
                "The Current Activity changed. Reopen its notes to edit."
            }
            check(syncedTask(taskId)?.let { it.id == taskId && it.description == expected } != false) {
                "The Task Description changed. Reopen it to review the latest text."
            }
            val body = CurrentDescriptionPatchDto(activity.id, activity.startAt, expected, description)
            val saved = api().patchCurrentDescription(taskId, body)
            check(saved.id == taskId && saved.description == description)
        }.onSuccess { onTaskChanged() }
    }

    suspend fun completeBattleTask(taskId: Int): Result<TaskCompletionResult> =
        syncedTask(taskId)?.let { task ->
            val activity = trackingState()
            if (activity.pending || activity.busy) return Result.failure(IllegalStateException("Finish syncing Activity Tracking before changing completion."))
            val running = activity.snapshot?.current?.takeIf { it.taskId == taskId }
            val operation = java.util.UUID.randomUUID().toString()
            val data = JsonObject(mapOf("captured_at" to JsonPrimitive(java.time.Instant.now().toString()),
                "running_id" to JsonPrimitive(running?.id), "keep_id" to JsonPrimitive(running?.plannedBlockId)))
            localTransition(taskId,"complete",data,operation).map { TaskCompletionResult(it,"local:$operation:${task.status.wire}",emptyList()) }
        } ?: taskCall(listOf(taskId, 0)) {
            api().completeBattleTask(taskId).let { response ->
                TaskCompletionResult(
                    response.task.toModel(),
                    response.undoToken,
                    response.removedPlannedBlockIds,
                )
            }
        }.onSuccess { onTaskChanged() }

    /** With [expectedTitle], a Subtask renamed since the person saw it stays unchanged. */
    suspend fun checkSubtask(subtaskId: Int, expectedTitle: String? = null) = setSubtaskChecked(subtaskId, true, expectedTitle)
    suspend fun uncheckSubtask(subtaskId: Int, expectedTitle: String? = null) = setSubtaskChecked(subtaskId, false, expectedTitle)

    private suspend fun setSubtaskChecked(id: Int, checked: Boolean, expectedTitle: String?): Result<Subtask> {
        val sync = battlePlanSync
        fun projected(): Subtask? {
            val view = sync?.view?.value ?: return null
            val resolved = view.ids[id] ?: id
            return view.tasks?.items?.asSequence()?.flatMap { it.subtasks }?.find { it.id == resolved }
        }
        if (sync != null && projected() != null) return call {
            sync.action("check", JsonObject(mapOf("checked" to JsonPrimitive(checked))), id,
                expectedTitle = expectedTitle).getOrThrow()
            checkNotNull(projected())
        }
        return taskCall(listOf(id)) {
            val body = SubtaskCheckDto(expectedTitle)
            try {
                (if (checked) api().checkSubtask(id, body) else api().uncheckSubtask(id, body)).toModel()
            } catch (error: HttpException) {
                if (expectedTitle == null || error.code() != 409) throw error
                throw IllegalStateException(SubtaskChangedMessage)
            }
        }
    }

    suspend fun reopenBattleTask(taskId: Int): Result<BattleTask> =
        if (syncedTask(taskId) != null) localTransition(taskId,"reopen",JsonObject(emptyMap()))
        else taskCall(listOf(taskId)) { api().reopenBattleTask(taskId).toModel() }.onSuccess { onTaskChanged() }

    suspend fun undoBattleTaskCompletion(taskId: Int, undoToken: String): Result<BattleTask> =
        if (undoToken.startsWith("local:")) localTransition(taskId,"undo",JsonObject(mapOf(
            "operation" to JsonPrimitive(undoToken.split(":")[1]), "previous" to JsonPrimitive(undoToken.substringAfterLast(":")))))
        else taskCall(listOf(taskId, 0)) { api().undoBattleTaskCompletion(taskId, TaskCompletionUndoDto(undoToken)).toModel() }.onSuccess { onTaskChanged() }

    suspend fun reorderBattleTasks(placements: List<TaskPlacement>): Result<Unit> =
        battlePlanSync?.action("order",TaskReorderDto(placements.map { TaskPlacementDto(it.taskId,it.status.wire,it.position) }).fields())?.map { Unit }
        ?: taskCall(placements.map { it.taskId }) {
        api().reorderBattleTasks(
            TaskReorderDto(placements.map { TaskPlacementDto(it.taskId, it.status.wire, it.position) })
        )
    }

    suspend fun archiveCompletedBattleTasks(taskIds: List<Int>): Result<Unit> {
        val sync = battlePlanSync ?: return taskCall(taskIds) { api().archiveCompletedBattleTasks(TaskIdsDto(taskIds)) }
        val view = sync.view.value
        val tasks = view.tasks?.items.orEmpty().associateBy { it.id }
        val placements = taskIds.map { id ->
            val task = tasks[view.ids[id] ?: id] ?: return Result.failure(IllegalStateException("Review completed tasks."))
            JsonObject(mapOf("task_id" to JsonPrimitive(task.id), "title" to JsonPrimitive(task.title)))
        }
        return sync.action("archive", JsonObject(mapOf("placements" to JsonArray(placements)))).map { Unit }
    }

    suspend fun unarchiveBattleTask(taskId: Int): Result<Unit> =
        taskCall(listOf(taskId)) { api().unarchiveBattleTask(taskId) }

    suspend fun trashBattleTask(taskId: Int): Result<String?> {
        val sync = battlePlanSync ?: return taskCall(listOf(taskId)) { api().trashBattleTask(taskId); null }
        val operation = java.util.UUID.randomUUID().toString()
        return sync.action("trash", JsonObject(emptyMap()), taskId, operation = operation).map { operation }
    }

    suspend fun undoTrash(taskId: Int, operation: String): Result<Unit> = call {
        checkNotNull(battlePlanSync).action("undo_trash", JsonObject(mapOf(
            "operation" to JsonPrimitive(operation)
        )), taskId).getOrThrow()
        Unit
    }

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

    suspend fun createRecurringTemplate(request: RecurringTemplateCreate): Result<RecurringTemplate> = onlineChange {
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
        onlineChange { api().createTimeGoal(body).toModel() }

    suspend fun replaceTimeGoal(id: Int, body: com.timebox.android.data.remote.TimeGoalWriteDto): Result<TimeGoal> =
        onlineChange { api().replaceTimeGoal(id, body).toModel() }

    suspend fun changeTimeGoalTarget(id: Int, minutes: Int): Result<Unit> =
        onlineChange { api().changeTimeGoalTarget(id, com.timebox.android.data.remote.TimeGoalTargetDto(minutes)) }

    suspend fun deleteTimeGoal(id: Int): Result<Unit> = onlineChange { api().deleteTimeGoal(id) }

    suspend fun tickHabit(templateId: Int, day: LocalDate): Result<HabitsWeek> =
        onlineChange { api().tickHabit(templateId, day.toString()).toModel() }

    suspend fun untickHabit(templateId: Int, day: LocalDate): Result<HabitsWeek> =
        onlineChange { api().untickHabit(templateId, day.toString()).toModel() }

    suspend fun tickHabitItem(templateId: Int, itemId: Int, day: LocalDate): Result<HabitsWeek> =
        onlineChange { api().tickHabitItem(templateId, itemId, day.toString()).toModel() }

    suspend fun untickHabitItem(templateId: Int, itemId: Int, day: LocalDate): Result<HabitsWeek> =
        onlineChange { api().untickHabitItem(templateId, itemId, day.toString()).toModel() }

    suspend fun getRoutineCalendar(templateId: Int, month: java.time.YearMonth?): Result<RoutineCalendar> =
        call { api().getRoutineCalendar(templateId, month?.atDay(1)?.toString()).toModel() }

    suspend fun getRecurringTemplate(templateId: Int): Result<RecurringTemplate> =
        call { api().getRecurringTemplate(templateId).toModel() }

    suspend fun patchRecurringTemplate(
        templateId: Int,
        patch: RecurringTemplatePatch,
    ): Result<RecurringTemplate> =
        onlineChange { api().patchRecurringTemplate(templateId, patch.toJson()).toModel() }

    suspend fun pauseRecurringTemplate(templateId: Int): Result<RecurringTemplate> =
        onlineChange { api().pauseRecurringTemplate(templateId).toModel() }

    suspend fun resumeRecurringTemplate(templateId: Int): Result<RecurringTemplate> =
        onlineChange { api().resumeRecurringTemplate(templateId).toModel() }

    suspend fun endRecurringTemplate(templateId: Int): Result<RecurringTemplate> =
        onlineChange { api().endRecurringTemplate(templateId).toModel() }

    suspend fun deleteRecurringTemplate(templateId: Int): Result<Unit> =
        onlineChange { api().deleteRecurringTemplate(templateId) }

    suspend fun deleteBlock(date: LocalDate, blockId: Int): Result<Day> =
        call {
            planner(date,blockId)?.let {
                it.action("block_delete",JsonObject(emptyMap()),blockId,date.toString()).getOrThrow()
                return@call checkNotNull(cachedDay(date))
            }
            confirmedChange { api().deleteBlock(date.toString(), blockId) }.toModel(dayElapsedRealtime)
        }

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

    private suspend fun <T> confirmedChange(block: suspend () -> T): T {
        val sync = battlePlanSync ?: return block()
        return sync.withDrainedQueue(block)
    }

    private suspend fun <T> onlineChange(block: suspend () -> T): Result<T> = call { confirmedChange(block) }

    private suspend fun <T> taskCall(ids: Collection<Int>, block: suspend () -> T): Result<T> = onlineChange {
        val journal = assistantTaskJournal
        if (journal == null) block() else journal.write(settings.first().assistantIdentity(), ids + ids.mapNotNull(taskParents::get), block)
    }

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

internal const val SubtaskChangedMessage = "This Subtask changed. Review it before checking."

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

internal fun BattleTaskCreate.toDto() = BattleTaskCreateDto(
    title = title,
    description = description,
    readyToPlan = readyToPlan,
    status = status.wire,
    projectId = projectId,
    parentId = parentId,
    taskTypeId = taskTypeSelection(taskTypeId, typeCleared),
    taskTypePath = pendingTypePath,
    urgency = urgency?.wire,
    importance = importance?.wire,
    deadlineDate = deadlineDate?.toString(),
    deadlineAt = deadlineAt?.toString(),
    reminderAt = reminderAt?.toString(),
    isBlocked = isBlocked,
    blockingReason = blockingReason,
)
