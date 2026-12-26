package com.timebox.android.data.remote

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import okhttp3.ResponseBody
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query
import retrofit2.http.Streaming

@Serializable
data class AccountInfo(val email: String, val admin: Boolean, val status: String, val timezone: String)

@Serializable
data class PlannerHealth(val today: String, val timezone: String)

@Serializable
data class AssistantGrant(
    val id: String,
    val client: String,
    @SerialName("created_at") val createdAt: String,
    val permissions: List<String>,
    @SerialName("assistant_id") val assistantId: String? = null,
    @SerialName("write_paused") val writePaused: Boolean = false,
)

@Serializable
data class ChatGPTModel(val slug: String, val name: String)

@Serializable
data class ChatGPTPlan(val enabled: Boolean, val model: String? = null, val models: List<ChatGPTModel> = emptyList())

interface TimeboxApi {
    @POST("analytics/screen")
    suspend fun screenViewed(@Query("page") page: String): Unit

    @GET("settings/chatgpt")
    suspend fun chatGPTPlan(): ChatGPTPlan

    @retrofit2.http.PUT("settings/chatgpt")
    suspend fun selectChatGPTModel(@Body selection: Map<String, String>): ChatGPTPlan

    @GET("sync/battle-plan/changes")
    suspend fun battlePlanChanges(@Query("revision") revision: Long): Boolean

    @POST("sync/battle-plan/snapshot?incremental=true")
    suspend fun battlePlanSnapshot(@Body body: JsonObject, @Query("base") base: String? = null): BattlePlanSnapshotDto

    @POST("sync/battle-plan/commands")
    suspend fun battlePlanCommand(@Body body: JsonObject): BattlePlanReceiptDto

    @GET("planner/health")
    suspend fun plannerHealth(): PlannerHealth

    @GET("account")
    suspend fun account(): AccountInfo

    @GET("account/grants")
    suspend fun grants(): List<AssistantGrant>

    @PATCH("account/assistants/{id}")
    suspend fun setAssistantAccess(@Path("id") id: String, @Body access: Map<String, Boolean>)

    @DELETE("account/assistants/{id}")
    suspend fun disconnectAssistant(@Path("id") id: String, @Query("grant") listed: List<String>)

    @DELETE("account/grants/{id}")
    suspend fun revokeGrant(@Path("id") id: String)

    @POST("account/sign-out-all")
    suspend fun signOutAll()

    @POST("account/delete")
    suspend fun deleteAccount()

    @Streaming
    @GET("account/export")
    suspend fun exportAccount(): ResponseBody

    @GET("change-history")
    suspend fun changeHistory(
        @Query("before") before: Long?,
        @Query("limit") limit: Int,
        @Query("task_id") taskId: Int?,
        @Query("needs_review") needsReview: Boolean?,
        @Query("source") source: String?,
        @Query("order") order: String?,
        @Query("status") status: String?,
    ): ChangeHistoryPage

    @POST("change-history/{id}/acknowledge")
    suspend fun acknowledgeChange(@Path("id") id: Long)

    @GET("google-calendar")
    suspend fun googleCalendar(@Query("date") date: String? = null): kotlinx.serialization.json.JsonObject
    @POST("google-calendar/{action}")
    suspend fun googleCalendarAction(@Path("action") action: String, @Body body: JsonObject, @Query("moves") moves: Boolean? = null): JsonObject
    @GET("time-goals")
    suspend fun timeGoals(@Query("week") week: String?): TimeGoalsWeekDto

    @GET("time-goals/{id}/period")
    suspend fun timeGoalPeriod(@Path("id") id: Int, @Query("anchor") anchor: String, @Query("week") week: String): TimeGoalDto

    @POST("time-goals")
    suspend fun createTimeGoal(@Body body: TimeGoalWriteDto): TimeGoalDto

    @PATCH("time-goals/{id}/target")
    suspend fun changeTimeGoalTarget(@Path("id") id: Int, @Body body: TimeGoalTargetDto)

    @POST("time-goals/{id}/replace")
    suspend fun replaceTimeGoal(@Path("id") id: Int, @Body body: TimeGoalWriteDto): TimeGoalDto

    @DELETE("time-goals/{id}")
    suspend fun deleteTimeGoal(@Path("id") id: Int)
    @POST("task-types/recommendation")
    suspend fun recommendTaskType(@Body body: TaskTypeRecommendationRequest): TaskTypeRecommendationDto
    @GET("trends")
    suspend fun trends(
        @Query("period") period: String,
        @Query("anchor") anchor: String?,
        @Query("start") start: String?,
        @Query("end") end: String?,
    ): TrendsDto

    @POST("planned-blocks/{id}/record-actual-as-planned")
    suspend fun recordPlanned(@Path("id") id: Int, @Body body: PlannedRecordingRequest): PlannedRecordingDto

    @POST("planned-blocks/{id}/undo-record-actual-as-planned")
    suspend fun undoRecordPlanned(@Path("id") id: Int, @Body body: RecordingUndoRequest)

    @POST("activity/reporting-timezone/initialize")
    suspend fun initializeReportingTimezone(@Body body: ReportingTimezoneDto): ActivitySnapshotDto

    @retrofit2.http.PUT("activity/reporting-timezone")
    suspend fun setReportingTimezone(@Body body: ReportingTimezoneDto): ActivitySnapshotDto

    @GET("activity")
    suspend fun getActivity(): ActivitySnapshotDto

    @GET("activity/workouts")
    suspend fun workouts(): JsonObject

    @POST("activity/workouts")
    suspend fun workout(@Body command: JsonObject): JsonObject

    @POST("activity/commands")
    suspend fun activityCommand(@Body body: ActivityCommandDto): ActivitySnapshotDto

    @POST("activity/plan-now")
    suspend fun planNow(@Body body: PlanNowRequestDto): ActivitySnapshotDto

    @POST("activity/plan-now/{id}/undo")
    suspend fun undoPlanNow(@Path("id") id: String): ActivitySnapshotDto

    @POST("days/plan")
    suspend fun commitPlan(@Body body: PlanningCommitDto): PlanningCommitResponseDto

    @GET("days")
    suspend fun listDays(@Query("limit") limit: Int = 120): List<DayListItemDto>

    @GET("days/chronicle")
    suspend fun chronicleMonth(@Query("month") month: String? = null): ChronicleMonthDto

    @GET("days/{date}")
    suspend fun getDay(@Path("date") date: String): DayDto

    @GET("days/{date}/preview")
    suspend fun getDayPreview(@Path("date") date: String): DayPreviewDto

    @GET("days/{date}/summary")
    suspend fun getDaySummary(@Path("date") date: String): DaySummaryDto

    @POST("days/{date}/blocks")
    suspend fun createBlock(
        @Path("date") date: String,
        @Body body: TimeBlockCreateDto,
    ): DayDto

    @PATCH("days/{date}/blocks/{blockId}")
    suspend fun patchBlock(
        @Path("date") date: String,
        @Path("blockId") blockId: Int,
        @Body body: JsonObject,
    ): DayDto

    @DELETE("days/{date}/blocks/{blockId}")
    suspend fun deleteBlock(
        @Path("date") date: String,
        @Path("blockId") blockId: Int,
    ): DayDto

    @POST("actual-blocks/start")
    suspend fun startActualBlock(@Body body: ActualBlockStartDto): ActualBlockDto

    @POST("actual-blocks")
    suspend fun createActualBlock(@Body body: ActualBlockCreateDto): ActualBlockDto

    @GET("actual-blocks/{actualBlockId}")
    suspend fun getActualBlock(@Path("actualBlockId") actualBlockId: Int): ActualBlockDto

    @GET("actual-blocks/active")
    suspend fun getActiveActualBlock(): ActualBlockDto?

    @PATCH("actual-blocks/{actualBlockId}")
    suspend fun patchActualBlock(
        @Path("actualBlockId") actualBlockId: Int,
        @Body body: ActualBlockPatchDto,
    ): ActualBlockDto

    @POST("actual-blocks/{actualBlockId}/finish")
    suspend fun finishActualBlock(@Path("actualBlockId") actualBlockId: Int): ActualBlockDto

    @DELETE("actual-blocks/{actualBlockId}")
    suspend fun deleteActualBlock(@Path("actualBlockId") actualBlockId: Int)

    @GET("task-types")
    suspend fun listTaskTypes(): List<TaskTypeDto>

    @POST("task-types")
    suspend fun createTaskType(@Body body: TaskTypeCreateDto): TaskTypeDto

    @PATCH("task-types/{id}")
    suspend fun renameTaskType(@Path("id") id: Int, @Body body: TaskTypeCreateDto): TaskTypeDto

    @POST("task-types/{id}/merge-preview")
    suspend fun previewTaskTypeMerge(@Path("id") id: Int, @Body body: TaskTypeMergeRequest): TaskTypeMergePreview

    @POST("task-types/{id}/merge")
    suspend fun mergeTaskType(@Path("id") id: Int, @Body body: TaskTypeMergeRequest): TaskTypeMergePreview

    @GET("task-types/{id}/delete-preview")
    suspend fun previewTaskTypeDeletion(@Path("id") id: Int): TaskTypeDeletePreview

    @DELETE("task-types/{id}")
    suspend fun deleteTaskType(
        @Path("id") id: Int,
        @Query("preview_token") previewToken: String,
        @Query("cascade_blocks") cascadeBlocks: Boolean? = null,
        @Query("migrate_blocks_to") migrateBlocksTo: Int? = null,
        @Query("clear_task_references") clearTaskReferences: Boolean = false,
        @Query("migrate_goals_to") migrateGoalsTo: Int? = null,
        @Query("delete_goals") deleteGoals: Boolean = false,
    )

    @GET("projects")
    suspend fun listProjects(): List<ProjectDto>

    @POST("projects/reorder")
    suspend fun reorderProjects(@Body body: JsonObject): List<ProjectDto>

    @POST("projects")
    suspend fun createProject(@Body body: ProjectCreateDto): ProjectDto

    @PATCH("projects/{projectId}")
    suspend fun patchProject(@Path("projectId") projectId: Int, @Body body: JsonObject): ProjectDto

    @DELETE("projects/{projectId}")
    suspend fun deleteProject(@Path("projectId") projectId: Int)

    @GET("tasks")
    suspend fun listBattleTasks(
        @Query("state") state: String,
        @Query("planning_date") planningDate: String? = null,
    ): BattleTaskListDto

    @POST("tasks")
    suspend fun createBattleTask(@Body body: BattleTaskCreateDto): BattleTaskDto

    @PATCH("tasks/{taskId}")
    suspend fun patchBattleTask(@Path("taskId") taskId: Int, @Body body: JsonObject): BattleTaskDto

    @PATCH("tasks/{taskId}/current-description")
    suspend fun patchCurrentDescription(@Path("taskId") taskId: Int, @Body body: CurrentDescriptionPatchDto): BattleTaskDto

    @POST("tasks/{taskId}/complete")
    suspend fun completeBattleTask(@Path("taskId") taskId: Int): TaskCompletionResponseDto

    @POST("subtasks/{subtaskId}/check")
    suspend fun checkSubtask(@Path("subtaskId") subtaskId: Int, @Body body: SubtaskCheckDto): SubtaskDto

    @POST("subtasks/{subtaskId}/uncheck")
    suspend fun uncheckSubtask(@Path("subtaskId") subtaskId: Int, @Body body: SubtaskCheckDto): SubtaskDto

    @POST("tasks/{taskId}/reopen")
    suspend fun reopenBattleTask(@Path("taskId") taskId: Int): BattleTaskDto

    @POST("tasks/{taskId}/undo-completion")
    suspend fun undoBattleTaskCompletion(
        @Path("taskId") taskId: Int,
        @Body body: TaskCompletionUndoDto,
    ): BattleTaskDto

    @POST("tasks/reorder")
    suspend fun reorderBattleTasks(@Body body: TaskReorderDto)

    @POST("tasks/archive-completed")
    suspend fun archiveCompletedBattleTasks(@Body body: TaskIdsDto)

    @POST("tasks/{taskId}/unarchive")
    suspend fun unarchiveBattleTask(@Path("taskId") taskId: Int)

    @DELETE("tasks/{taskId}")
    suspend fun trashBattleTask(@Path("taskId") taskId: Int): BattleTaskDto

    @POST("tasks/{taskId}/restore")
    suspend fun restoreBattleTask(@Path("taskId") taskId: Int)

    @DELETE("tasks/{taskId}/permanent")
    suspend fun permanentlyDeleteBattleTask(@Path("taskId") taskId: Int)

    @GET("reminders/due")
    suspend fun listDueReminders(): List<DueReminderDto>

    @POST("reminders/{taskId}/claim")
    suspend fun claimReminder(@Path("taskId") taskId: Int, @Body body: ReminderClaimRequestDto): ReminderClaimDto

    @POST("reminders/{taskId}/delivered")
    suspend fun acknowledgeReminder(@Path("taskId") taskId: Int, @Body body: ReminderClaimActionDto)

    @POST("reminders/{taskId}/release")
    suspend fun releaseReminder(@Path("taskId") taskId: Int, @Body body: ReminderClaimActionDto)

    @POST("recurring-templates/preview")
    suspend fun previewRecurrence(@Body body: RecurrenceRuleDto): RecurrencePreviewDto

    @GET("recurring-templates")
    suspend fun listRecurringTemplates(@Query("status") status: String): List<RecurringTemplateDto>

    @POST("recurring-templates")
    suspend fun createRecurringTemplate(@Body body: RecurringTemplateCreateDto): RecurringTemplateDto

    @GET("recurring-templates/{templateId}")
    suspend fun getRecurringTemplate(@Path("templateId") templateId: Int): RecurringTemplateDto

    @GET("habits")
    suspend fun habitsWeek(@Query("week") week: String?): HabitsWeekDto

    @POST("habits/{templateId}/days/{day}")
    suspend fun tickHabit(@Path("templateId") templateId: Int, @Path("day") day: String): HabitsWeekDto

    @DELETE("habits/{templateId}/days/{day}")
    suspend fun untickHabit(@Path("templateId") templateId: Int, @Path("day") day: String): HabitsWeekDto

    @POST("habits/{templateId}/items/{itemId}/days/{day}")
    suspend fun tickHabitItem(
        @Path("templateId") templateId: Int, @Path("itemId") itemId: Int, @Path("day") day: String,
    ): HabitsWeekDto

    @DELETE("habits/{templateId}/items/{itemId}/days/{day}")
    suspend fun untickHabitItem(
        @Path("templateId") templateId: Int, @Path("itemId") itemId: Int, @Path("day") day: String,
    ): HabitsWeekDto

    @GET("recurring-templates/{templateId}/calendar")
    suspend fun getRoutineCalendar(@Path("templateId") templateId: Int, @Query("month") month: String?): RoutineCalendarDto

    @PATCH("recurring-templates/{templateId}")
    suspend fun patchRecurringTemplate(
        @Path("templateId") templateId: Int,
        @Body body: JsonObject,
    ): RecurringTemplateDto

    @POST("recurring-templates/{templateId}/pause")
    suspend fun pauseRecurringTemplate(@Path("templateId") templateId: Int): RecurringTemplateDto

    @POST("recurring-templates/{templateId}/resume")
    suspend fun resumeRecurringTemplate(@Path("templateId") templateId: Int): RecurringTemplateDto

    @POST("recurring-templates/{templateId}/end")
    suspend fun endRecurringTemplate(@Path("templateId") templateId: Int): RecurringTemplateDto

    @DELETE("recurring-templates/{templateId}")
    suspend fun deleteRecurringTemplate(@Path("templateId") templateId: Int)
}
