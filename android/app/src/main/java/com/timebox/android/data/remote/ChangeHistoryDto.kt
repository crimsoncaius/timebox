package com.timebox.android.data.remote

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class ChangeHistoryPage(
    val items: List<ChangeHistoryEntry>,
    @SerialName("next_before") val nextBefore: Long?,
)

@Serializable
data class ChangeHistoryEntry(
    val id: Long,
    @SerialName("occurred_at") val occurredAt: String,
    val source: ChangeSource,
    val summary: String,
    val details: List<String>,
    @SerialName("needs_review") val needsReview: Boolean,
    @SerialName("review_id") val reviewId: Long?,
    @SerialName("attempt_status") val attemptStatus: String? = null,
) {
    val canAcknowledge: Boolean get() = source == ChangeSource.Mcp && needsReview
}

@Serializable
enum class ChangeSource(val wireName: String) {
    @SerialName("manual") Manual("manual"),
    @SerialName("assistant") Assistant("assistant"),
    @SerialName("quick_tracking") QuickTracking("quick_tracking"),
    @SerialName("mcp") Mcp("mcp"),
    @SerialName("system") System("system"),
}
