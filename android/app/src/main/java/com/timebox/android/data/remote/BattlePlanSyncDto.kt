package com.timebox.android.data.remote

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

internal fun battlePlanSnapshotRequest(revision: Long?, operations: List<String>): JsonObject = buildJsonObject {
    put("revision", revision)
    putJsonArray("operations") { operations.forEach { add(it) } }
}

@Serializable
internal data class BattlePlanCommand(
    val operationId: String,
    val title: String,
    val taskId: Int?,
    val expectedTitle: String?,
) {
    fun toRequest(): JsonObject = buildJsonObject {
        put("operation_id", operationId)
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
    @SerialName("writes_enabled") val writesEnabled: Boolean = false,
)

@Serializable
data class BattlePlanReceiptDto(
    @SerialName("operation_id") val operationId: String,
    @SerialName("task_id") val taskId: Int,
    val revision: Long,
)
