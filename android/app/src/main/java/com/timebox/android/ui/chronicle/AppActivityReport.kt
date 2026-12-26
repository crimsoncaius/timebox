package com.timebox.android.ui.chronicle

import android.content.Context
import android.util.AtomicFile
import com.timebox.android.data.Day
import com.timebox.android.ui.day.UntrackedGap
import com.timebox.android.ui.day.untrackedGaps
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.hhmm
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Properties

internal fun usageDuration(millis: Long) = when {
    millis in 1..59_999 -> "<1m"
    else -> durationShort((millis / 60_000).toInt())
}

private val sessionClock = DateTimeFormatter.ofPattern("HH:mm:ss")
internal fun sessionTime(at: Long, zone: ZoneId): String = sessionClock.format(Instant.ofEpochMilli(at).atZone(zone))
internal fun sessionMinute(at: Long, zone: ZoneId): Int =
    Instant.ofEpochMilli(at).atZone(zone).toLocalTime().toSecondOfDay() / 60

internal enum class AppSort(val label: String) { Time("Time"), Sessions("Sessions"), Name("A–Z") }

internal data class UsageReport(
    val date: LocalDate,
    val zone: ZoneId,
    val week: Map<LocalDate, UsageTotals>,
    val identities: Map<String, AppIdentity>,
) {
    val usage = week.getValue(date)
    val total = usage.totalMillis
    val previous = week[date.minusDays(1)]?.takeIf { it.available }?.totalMillis
    val byApp = usage.sessions.groupBy { it.packageName }

    fun sortedApps(sort: AppSort): List<String> {
        val byTime = compareByDescending<String> { usage.apps.getValue(it) }
        val byName = compareBy<String> { identities.getValue(it).label.lowercase() }
        return usage.apps.keys.sortedWith(when (sort) {
            AppSort.Name -> byName
            AppSort.Time -> byTime.then(byName)
            AppSort.Sessions -> compareByDescending<String> { byApp[it]?.size ?: 0 }.then(byTime).then(byName)
        })
    }
}

internal fun readReport(context: Context, date: LocalDate, zone: ZoneId, selectedApp: String?): UsageReport {
    val week = DeviceHistory.week(context, date, zone)
    val names = week.getValue(date).apps.keys + listOfNotNull(selectedApp)
    return UsageReport(date, zone, week, names.associateWith { context.appIdentity(it) })
}

// Return one entry point per gap. Only the existing Day editor may create an Actual Block.
internal fun reviewableSessions(day: Day, sessions: List<AppSession>): Map<AppSession, List<UntrackedGap>> {
    val zone = ZoneId.of(day.timezone)
    val gaps = untrackedGaps(day, day.nowMinuteAt())
    return buildMap {
        for (gap in gaps.asReversed()) {
            val start = day.date.atStartOfDay().plusMinutes(gap.startMinute.toLong())
            val end = day.date.atStartOfDay().plusMinutes(gap.endMinute.toLong())
            // A repeated wall time cannot unambiguously address a Day draft.
            if (listOf(start, end).any { zone.rules.getValidOffsets(it).size != 1 }) continue
            val from = start.atZone(zone).toInstant().toEpochMilli()
            val until = end.atZone(zone).toInstant().toEpochMilli()
            val latest = sessions.lastOrNull { it.startMillis < until && it.endMillis > from }
            if (latest != null) put(latest, get(latest).orEmpty() + gap)
        }
    }
}

internal val UntrackedGap.rangeLabel get() = "${hhmm(startMinute)}–${hhmm(endMinute)}"

internal fun dominantApp(sessions: List<AppSession>): String? {
    val times = sessions.groupBy { it.packageName }.mapValues { (_, rows) -> rows.sumOf { it.durationMillis } }
    val total = times.values.sum()
    return times.entries.singleOrNull { it.value > total / 2 }?.key
}

// Only the user-selected association is stored, never session details or inferred labels.
// Keep it scoped to this planner and out of Android's backups.
internal class AppTypeChoices(context: Context, account: String?) {
    private val path = File(context.noBackupFilesDir, "app-types-${account ?: "local"}.properties")

    private fun read(): Properties = Properties().apply {
        if (path.exists()) AtomicFile(path).openRead().use { load(it) }
    }

    suspend fun get(name: String): Int? = withContext(Dispatchers.IO) {
        read().getProperty(name)?.toIntOrNull()
    }

    suspend fun set(name: String, id: Int?) = withContext(Dispatchers.IO) {
        val entries = read()
        if (id == null) entries.remove(name) else entries.setProperty(name, id.toString())
        val file = AtomicFile(path)
        val out = file.startWrite()
        try {
            entries.store(out, null)
            file.finishWrite(out)
        } catch (e: Exception) {
            file.failWrite(out)
            throw e
        }
    }
}

// New Task Types may have a negative planner-local ID until sync acknowledges the create.
// Only the permanent ID may enter an Actual Block.
internal fun resolvedAppTypeId(choice: Int?, ids: Map<Int, Int>): Int? =
    choice?.let { if (it > 0) it else ids[it]?.takeIf { mapped -> mapped > 0 } }
