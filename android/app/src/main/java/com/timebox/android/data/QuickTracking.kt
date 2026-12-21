package com.timebox.android.data

import com.timebox.android.data.remote.*
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import java.time.Instant
import java.time.ZoneId

internal const val DEFAULT_QUICK_RETRY_WINDOW_SECONDS = 900L

@Serializable data class QuickHabitResult(
    val status: String,
    @SerialName("proposal_id") val proposalId: String? = null,
    val label: String? = null,
    val date: String? = null,
    val action: String? = null,
    val summary: String? = null,
    @SerialName("undo_available") val undoAvailable: Boolean = false,
)

@Serializable data class QuickInterpretation(
    @SerialName("request_id") val requestId: String,
    val question: String,
    val source: String,
    val action: String?,
    @SerialName("task_type_id") val taskTypeId: Int? = null,
    @SerialName("effective_at") val effectiveAt: String? = null,
    @SerialName("received_at") val receivedAt: String,
    val timezone: String,
    val timing: String? = null,
    val message: String,
    @SerialName("effective_end") val effectiveEnd: String? = null,
    @SerialName("block_name") val blockName: String? = null,
    @SerialName("task_id") val taskId: Int? = null,
    val task: LinkedTaskDto? = null,
    @SerialName("retry_window_seconds") val retryWindowSeconds: Long = DEFAULT_QUICK_RETRY_WINDOW_SECONDS,
    val assistant: Boolean = false,
    val clarification: Boolean = false,
    @SerialName("habit_result") val habitResult: QuickHabitResult? = null,
)

data class QuickLocalReview(val interpretation: QuickInterpretation, val rejected: Boolean)

/** Mirrors the lab's reducer while leaving interval reconciliation to the journal. */
fun quickTrackingKind(result: QuickInterpretation, snapshot: ActivitySnapshotDto, now: Instant): ActivityKind? {
    require(result.action in listOf("track", "stop")) { result.message }
    val at = Instant.parse(result.effectiveAt)
    val received = Instant.parse(result.receivedAt)
    val zone = ZoneId.of(result.timezone)
    require(snapshot.reportingTimezone == result.timezone) { "Reporting Time Zone changed. Retry the command." }
    require(at <= received) { "Choose a time no later than now." }
    require(now >= received.minusSeconds(5) && now <= received.plusSeconds(result.retryWindowSeconds) &&
        now.atZone(zone).toLocalDate() == received.atZone(zone).toLocalDate()) { "This command expired. Correct the activity in Day." }
    val end = result.effectiveEnd?.let(Instant::parse)
    if (end == null) require(at.atZone(zone).toLocalDate() == received.atZone(zone).toLocalDate()) {
        "Specify both a start and an end for an earlier day."
    }
    val current = snapshot.current
    if (result.action == "stop") {
        require(end == null) { "Stop tracking requires one time." }
        return if (snapshot.records.any { it.endAt == null || Instant.parse(it.endAt) > at }) ActivityKind.Stop else null
    }
    require(snapshot.taskTypes.any { it.id == result.taskTypeId }) { "Task Types changed. Retry the command." }
    if (end != null) {
        require(end > at && end <= received) { "Choose a positive interval that ends no later than now." }
        require(snapshot.records.none { Instant.parse(it.startAt) < end && (it.endAt == null || Instant.parse(it.endAt) > at) }) {
            "This interval overlaps recorded activity. Correct it in Day."
        }
        return ActivityKind.Add
    }
    if (current != null && current.taskTypeId == result.taskTypeId && current.name == result.blockName &&
        current.taskId == result.taskId) {
        val previous = Instant.parse(current.startAt)
        if (at < previous && snapshot.records.any { row ->
                Instant.parse(row.startAt) < previous && (row.endAt == null || Instant.parse(row.endAt) > at)
            }) return ActivityKind.Switch
        return if (result.timing == "extract" && at != previous) ActivityKind.Edit else null
    }
    return if (current == null) ActivityKind.Start else ActivityKind.Switch
}
