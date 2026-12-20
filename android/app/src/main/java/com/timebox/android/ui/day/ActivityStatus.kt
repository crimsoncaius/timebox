package com.timebox.android.ui.day

data class StatusFlags(
    val offline: Boolean,
    val pending: Boolean,
    val busy: Boolean,
    val hasSnapshot: Boolean,
    val error: String?,
    val refreshing: Boolean = false,
)

internal fun com.timebox.android.data.ActivityUiState.statusFlags() = StatusFlags(
    offline = offline, pending = pending, busy = busy,
    hasSnapshot = snapshot != null, error = error, refreshing = refreshing,
)

fun compactStatusLabel(flags: StatusFlags) = when {
    flags.refreshing && flags.pending -> "Unsynced"
    !flags.hasSnapshot -> "Connection required"
    flags.offline && flags.busy -> "Offline · Saving…"
    flags.offline && flags.pending -> "Offline · Unsynced"
    flags.offline -> "Offline"
    flags.busy -> "Saving…"
    flags.pending || flags.error != null -> "Unsynced"
    else -> "Synced"
}

fun statusAttention(flags: StatusFlags) =
    flags.offline || flags.pending || flags.busy || !flags.hasSnapshot || flags.error != null

fun statusConnecting(flags: StatusFlags) =
    flags.refreshing || (!flags.hasSnapshot && flags.error == null && !flags.offline)

fun statusMarkKind(flags: StatusFlags) = when {
    statusConnecting(flags) && !flags.pending -> "progress"
    statusAttention(flags) -> "chip"
    else -> null
}

fun statusShowsRetry(flags: StatusFlags) = !statusConnecting(flags) && (flags.error != null || flags.pending)
