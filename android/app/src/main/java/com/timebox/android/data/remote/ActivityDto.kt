package com.timebox.android.data.remote

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable enum class ActivityKind {
    @SerialName("check_in") CheckIn,
    @SerialName("start") Start,
    @SerialName("switch") Switch,
    @SerialName("undo_switch") UndoSwitch,
    @SerialName("stop") Stop,
    @SerialName("add") Add,
    @SerialName("edit") Edit,
    @SerialName("move_boundary") MoveBoundary,
    @SerialName("delete") Delete,
}
@Serializable enum class ActivityOutcome {
    @SerialName("applied") Applied,
    @SerialName("conflict") Conflict,
    @SerialName("superseded") Superseded,
}

@Serializable data class ActivityCalibrationDto(
    @SerialName("server_at") val serverAt: String,
    @SerialName("offset_ms") val offsetMs: Long,
)
@Serializable data class ActivityEffectiveDto(val mode: String, val at: String? = null, val end: String? = null)
@Serializable data class ActivityCommandDto(
    @SerialName("operation_id") val operationId: String,
    @SerialName("device_id") val deviceId: String,
    val sequence: Int,
    @SerialName("action_at") val actionAt: String,
    val calibration: ActivityCalibrationDto,
    @SerialName("base_cursor") val baseCursor: Int,
    val effective: ActivityEffectiveDto,
    @SerialName("target_id") val targetId: Int?,
    val kind: ActivityKind,
    @SerialName("task_type_id") val taskTypeId: Int? = null,
    val name: String? = null,
    @SerialName("task_id") val taskId: Int? = null,
    @SerialName("planned_block_id") val plannedBlockId: Int? = null,
    val note: String? = null,
    @SerialName("selection_snapshot") val selectionSnapshot: Boolean = false,
    @SerialName("target_source") val targetSource: String? = null,
    @SerialName("target_start_at") val targetStartAt: String? = null,
    @SerialName("check_in") val checkIn: CheckInEventDto? = null,
    val clear_fields: List<String> = emptyList(),
    @SerialName("predecessor_id") val predecessorId: String? = null,
    @SerialName("undo_operation_id") val undoOperationId: String? = null,
    @SerialName("quick_tracking_id") val quickTrackingId: String? = null,
    @SerialName("assistant_proposal_id") val assistantProposalId: String? = null,
    @SerialName("task_type_path") val taskTypePath: String? = null,
    @SerialName("current_note_only") val currentNoteOnly: Boolean = false,
    @SerialName("stop_if_unchanged") val stopIfUnchanged: Boolean = false,
)
@Serializable data class CurrentDescriptionPatchDto(
    @SerialName("activity_id") val activityId: Int,
    @SerialName("start_at") val startAt: String,
    @SerialName("expected_description") val expectedDescription: String,
    val description: String,
)
/** The title the person saw. The server leaves a Subtask renamed since then unchanged. */
@Serializable data class SubtaskCheckDto(@SerialName("expected_title") val expectedTitle: String? = null)
@Serializable data class ActivityAcknowledgementDto(
    @SerialName("operation_id") val operationId: String,
    val outcome: ActivityOutcome,
)
@Serializable data class ActivitySnapshotDto(
    @SerialName("check_in") val checkIn: CheckInStateDto? = null,
    val protocol: String = "activity-online-v1",
    val cursor: Int,
    @SerialName("server_at") val serverAt: String,
    @SerialName("reporting_timezone_initialized") val reportingTimezoneInitialized: Boolean? = null,
    @SerialName("reporting_timezone") val reportingTimezone: String,
    val current: ActualBlockDto?,
    val records: List<ActualBlockDto>,
    val acknowledgement: ActivityAcknowledgementDto? = null,
    @SerialName("task_types") val taskTypes: List<TaskTypeDto> = emptyList(),
    @SerialName("offline_ready") val offlineReady: Boolean = false,
    @SerialName("switch_history_ready") val switchHistoryReady: Boolean = false,
    /** Start may take effect from an earlier instant, replacing time like a switch, with the same Undo. */
    @SerialName("start_history_ready") val startHistoryReady: Boolean = false,
    @SerialName("operation_outcomes") val operationOutcomes: Map<String, ActivityOperationOutcomeDto> = emptyMap(),
    val plans: List<ActivityPlanDto> = emptyList(),
    val provenance: Map<String, String> = emptyMap(),
    val coverage: List<ActivityCoverageDto> = emptyList(),
    @SerialName("plan_now_revision") val planNowRevision: String? = null,
    @SerialName("plan_now_undo") val planNowUndo: String? = null,
)

@Serializable data class PlanNowRequestDto(
    @SerialName("operation_id") val operationId: String,
    val revision: String,
    @SerialName("current_id") val currentId: Int?,
    @SerialName("effective_at") val effectiveAt: String,
    val minutes: Int,
    @SerialName("task_type_id") val taskTypeId: Int? = null,
    @SerialName("task_id") val taskId: Int? = null,
    val name: String? = null,
    @SerialName("replace_plan_ids") val replacePlanIds: List<Int> = emptyList(),
    @SerialName("task_type_path") val taskTypePath: String? = null,
)
@Serializable data class ActivityCoverageDto(
    val start: String, val end: String?,
    @SerialName("record_id") val recordId: Int?,
    val order: List<kotlinx.serialization.json.JsonPrimitive>,
)
@Serializable data class ActivityOperationOutcomeDto(
    @SerialName("device_id") val deviceId: String,
    val outcome: ActivityOutcome,
    @SerialName("superseded_by") val supersededBy: String? = null,
)

@Serializable data class ActivityPlanDto(
    val id: Int,
    @SerialName("task_type_id") val taskTypeId: Int,
    @SerialName("task_id") val taskId: Int? = null,
    val name: String? = null, val note: String? = null,
    @SerialName("start_at") val startAt: String,
    @SerialName("end_at") val endAt: String,
    @SerialName("task_title") val taskTitle: String? = null,
)

@kotlinx.serialization.Serializable
data class ReportingTimezoneDto(val timezone: String)

@Serializable data class CheckInStateDto(
    val enabled: Boolean = true, @SerialName("threshold_minutes") val thresholdMinutes: Int = 60,
    val generation: String, val rearm: Int, @SerialName("armed_at") val armedAt: String? = null, @SerialName("active_at") val activeAt: String? = null,
    val question: CheckInQuestionDto? = null,
)
@Serializable data class CheckInQuestionDto(val id: String, @SerialName("created_at") val createdAt: String, @SerialName("candidate_device") val candidateDevice: String? = null, @SerialName("candidate_operation_id") val candidateOperationId: String? = null, val delivery: CheckInDeliveryDto? = null)
@Serializable data class CheckInDeliveryDto(@SerialName("device_id") val deviceId: String, @SerialName("operation_id") val operationId: String, val at: String, val dismissed: Boolean = false)
@Serializable data class CheckInEventDto(
    val action: String, val generation: String? = null, val rearm: Int = 0,
    @SerialName("question_id") val questionId: String? = null, val enabled: Boolean? = null,
    @SerialName("threshold_minutes") val thresholdMinutes: Int? = null,
    val capability: String = "unsupported", val permission: String = "unavailable", val observed: String = "unknown",
    @SerialName("coverage_start") val coverageStart: String? = null,
    @SerialName("coverage_end") val coverageEnd: String? = null,
)
