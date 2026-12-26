package com.timebox.android.ui.chronicle

import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.temporal.ChronoField

// Keep known IDs for archived apps that are no longer installed or visible to PackageManager.
internal val defaultUsageExclusions = setOf(
    "com.timebox.android", "com.timebox.android.issue353", "com.timebox.android.issue353.dev",
    "com.android.settings", "com.android.systemui",
    "com.android.launcher", "com.android.launcher2", "com.android.launcher3",
    "com.google.android.apps.nexuslauncher",
)

/** Half-open epoch interval. Class names, content and raw Android events never leave the reader. */
internal data class AppSession(val packageName: String, val startMillis: Long, val endMillis: Long) {
    val durationMillis get() = endMillis - startMillis

    fun clipped(fromMillis: Long, untilMillis: Long): AppSession? {
        val start = maxOf(fromMillis, startMillis)
        val end = minOf(untilMillis, endMillis)
        if (start >= end) return null
        return if (start == startMillis && end == endMillis) this else copy(startMillis = start, endMillis = end)
    }
}

internal data class UsageTotals(
    // Empty for summaries that mixed excluded apps into hourly totals without timestamps.
    val hours: List<Long>,
    val apps: Map<String, Long>,
    val sessions: List<AppSession> = emptyList(),
    val available: Boolean = true,
) {
    val totalMillis = apps.values.sum()
}

internal fun MutableList<AppSession>.appendSession(session: AppSession) {
    val previous = lastOrNull()
    if (previous?.packageName == session.packageName && previous.endMillis == session.startMillis) {
        this[lastIndex] = previous.copy(endMillis = session.endMillis)
    } else add(session)
}

/** Count only the most recently resumed app, including in split screen. */
internal class AppUsage(private val excludedPackages: Set<String> = defaultUsageExclusions) {
    private var active: String? = null
    private var activity: String? = null
    private var since = Long.MIN_VALUE
    private var screenOff = false
    private var locked = false
    val sessions = mutableListOf<AppSession>()

    fun foreground(time: Long, name: String?, className: String? = null) {
        if (time < since) return
        active?.let { if (time > since) sessions.appendSession(AppSession(it, since, time)) }
        since = time
        // Switching to an excluded app still ends the previous session, even without a pause.
        active = name?.takeUnless { screenOff || locked || it.isBlank() || it in excludedPackages }
        activity = className
    }

    fun background(time: Long, name: String?, className: String? = null) {
        if (active != name || (activity != null && className != null && activity != className)) return
        foreground(time, null)
    }

    fun screen(time: Long, interactive: Boolean) {
        screenOff = !interactive
        if (screenOff) foreground(time, null)
    }

    fun keyguard(time: Long, shown: Boolean) {
        locked = shown
        if (locked) foreground(time, null)
    }

    // An unexpected restart gives no evidence of when the phone stopped being used.
    fun restart() {
        active = null
        activity = null
        screenOff = false
        locked = false
    }
}

/** Project absolute sessions onto the same civil day and hours as Day, including DST folds. */
internal fun usageForDay(
    day: LocalDate, zone: ZoneId, sessions: List<AppSession>, observed: Boolean,
    excludedPackages: Set<String> = defaultUsageExclusions,
): UsageTotals {
    val start = day.atStartOfDay(zone).toInstant().toEpochMilli()
    val end = day.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli()
    val transition = zone.rules.nextTransition(Instant.ofEpochMilli(start))?.instant?.toEpochMilli()
    val hours = LongArray(24)
    val apps = mutableMapOf<String, Long>()
    val clipped = mutableListOf<AppSession>()
    var available = observed
    for (original in sessions) {
        val session = original.clipped(start, end) ?: continue
        available = true
        if (session.packageName in excludedPackages) continue
        clipped.appendSession(session)
        apps[session.packageName] = (apps[session.packageName] ?: 0) + session.durationMillis
        var at = session.startMillis
        while (at < session.endMillis) {
            val local = Instant.ofEpochMilli(at).atZone(zone)
            val nextHour = at + 3_600_000L - local.get(ChronoField.MILLI_OF_DAY) % 3_600_000
            // Clock changes may happen partway through an hour, e.g. the Chatham Islands.
            val stop = minOf(session.endMillis, nextHour, transition?.takeIf { it > at } ?: end)
            hours[local.hour] += stop - at
            at = stop
        }
    }
    return UsageTotals(hours.toList(), apps, clipped, available)
}
