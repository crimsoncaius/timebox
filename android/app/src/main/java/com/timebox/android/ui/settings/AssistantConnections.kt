package com.timebox.android.ui.settings

import com.timebox.android.data.remote.AssistantGrant
import com.timebox.android.data.remote.TimeboxApi
import retrofit2.HttpException

internal const val AccessAlreadyRemoved = "That access was already removed. The list is now up to date."

internal val AssistantGrant.groupId get() = assistantId ?: id

internal val AssistantGrant.access get() = when {
    writePaused -> "Changes paused"
    "write" in permissions -> "Read and write"
    else -> "Read only"
}

/** Seconds separate connections approved within the same minute. */
internal val AssistantGrant.connected get() = "${createdAt.take(19).replace('T', ' ')} UTC"

internal fun AssistantGrant.connectionLabel(grants: List<AssistantGrant>) =
    if (grants.any { it.id != id && it.connected == connected }) "$connected · ${id.take(8).lowercase()}" else connected

internal fun revokeExplanation(grant: AssistantGrant, grants: List<AssistantGrant>) =
    "Remove only this connection for ${grant.client}. ${grant.access}, connected ${grant.connectionLabel(grants)}."

/** Removes only the connections the user saw. One added since then keeps its access. */
internal suspend fun TimeboxApi.disconnect(listed: List<AssistantGrant>) {
    val first = listed.first()
    if (first.assistantId == null) revokeGrant(first.id)
    else disconnectAssistant(first.assistantId, listed.map { it.id })
}

/** False when another client already removed the access. */
internal suspend fun removedNow(change: suspend () -> Unit): Boolean = try {
    change()
    true
} catch (error: HttpException) {
    if (error.code() != 404) throw error
    false
}

internal fun stillConnected(disconnected: List<AssistantGrant>, current: List<AssistantGrant>): String? {
    val newer = current.firstOrNull { it.groupId == disconnected.first().groupId } ?: return null
    return "Removed the listed connections. ${newer.client} has a newer connection that still has access."
}
