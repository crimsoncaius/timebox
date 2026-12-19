package com.timebox.android.data.remote

import kotlinx.serialization.Serializable
import kotlinx.serialization.SerialName

@Serializable
data class TaskTypeRecommendationRequest(
    val automatic: Boolean = false,
    val name: String = "",
    @SerialName("picker_query") val pickerQuery: String = "",
    @SerialName("linked_task_name") val linkedTaskName: String = "",
)

@Serializable
data class TaskTypeRecommendationDto(
    @SerialName("task_type_id") val taskTypeId: Int? = null,
    val confidence: Double? = null,
    val reason: String,
    @SerialName("new_path") val newPath: String? = null,
    val alternatives: List<Int> = emptyList(),
)
