package com.timebox.android.data.remote

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

internal fun battlePlanSnapshotRequest(revision: Long?, operations: List<String>): JsonObject = buildJsonObject {
    put("window", true)
    put("revision", revision)
    putJsonArray("operations") { operations.forEach { add(it) } }
}

@Serializable
internal data class BattlePlanCommand(
    val operationId: String,
    val title: String,
    val taskId: Int?,
    val expectedTitle: String?,
    val action: JsonObject? = null,
) {
    fun toRequest(): JsonObject = buildJsonObject {
        put("operation_id", operationId)
        if (action != null) { action.forEach { (k,v) -> put(k,v) }; return@buildJsonObject }
        put("title", title)
        put("task_id", taskId)
        put("expected_title", expectedTitle)
    }
}

@Serializable
data class BattlePlanSnapshotDto(
    val revision: Long,
    val tasks: BattleTaskListDto?,
    val projects: List<ProjectDto>,
    @SerialName("task_types") val taskTypes: List<TaskTypeDto>,
    val receipts: List<BattlePlanReceiptDto>,
    val days: List<DayDto> = emptyList(),
    val recurring: Map<String,List<BattleTaskDto>> = emptyMap(),
    @SerialName("online_blocks") val onlineBlocks: List<Int> = emptyList(),
    @SerialName("writes_enabled") val writesEnabled: Boolean = false,
    val token: String? = null,
    val delta: PlannerDeltaDto? = null,
)

@Serializable
data class PlannerDeltaDto(
    val base: String,
    val revision: Long,
    @SerialName("task_ids") val taskIds: List<Int>,
    @SerialName("day_clocks") val dayClocks: Map<String, String>,
)

@Serializable
data class BattlePlanReceiptDto(
    @SerialName("operation_id") val operationId: String,
    @SerialName("task_id") val taskId: Int,
    val revision: Long,
    val result: JsonObject? = null,
)
