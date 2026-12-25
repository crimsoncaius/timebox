package com.timebox.android.ui.chronicle

import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.NoSuchFileException
import java.nio.file.StandardCopyOption
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

internal const val UTC_DAY_MS = 86_400_000L
internal fun utcDayStart(time: Long) = Math.floorDiv(time, UTC_DAY_MS) * UTC_DAY_MS

// A UTC day may cover two reporting dates. Keep coverage at modern time-zone boundaries
// without retaining the precise timestamps of uncounted events (including Timebox opens).
private const val QUARTER_HOUR = 15 * 60_000L
private fun observationBucket(time: Long) = time - Math.floorMod(time, QUARTER_HOUR)

/** Device preference independent of the planner account and the deletable history directory. */
internal class ExcludedAppStore(noBackupDirectory: File) {
    private val path = File(noBackupDirectory, "app-usage-exclusions-v1").toPath()

    fun read(): Set<String> = try {
        Files.readAllLines(path).toSet()
    } catch (_: NoSuchFileException) {
        // Propagate other read errors so a failed read cannot silently re-enable capture.
        emptySet()
    }

    fun write(packages: Set<String>) {
        if (packages.isEmpty()) {
            Files.deleteIfExists(path)
            return
        }
        if (packages.any { it.isBlank() || '\r' in it || '\n' in it }) throw IOException("Invalid package name")
        val temp = Files.createTempFile(path.parent, "app-usage-exclusions", ".tmp")
        try {
            Files.write(temp, packages.sorted())
            Files.move(temp, path, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        } finally {
            Files.deleteIfExists(temp)
        }
    }
}

/** One UTC day, independent of device travel and of the selected planner's time zone. */
internal data class UsageSnapshot(
    val through: Long,
    val sessions: List<AppSession>,
    val lastEvent: Long?,
    val firstEvent: Long? = lastEvent,
) {
    fun excluding(packages: Set<String>): UsageSnapshot {
        val kept = sessions.filterNot { it.packageName in packages }
        val first = listOfNotNull(firstEvent, sessions.firstOrNull()?.startMillis).minOrNull()
        val last = listOfNotNull(lastEvent, sessions.lastOrNull()?.endMillis?.minus(1)).maxOrNull()
        return copy(sessions = kept, firstEvent = first?.let(::observationBucket), lastEvent = last?.let(::observationBucket))
    }

    // Android may have pruned the start of the day since the previous capture.
    fun extend(fresh: UsageSnapshot): UsageSnapshot {
        if (through >= fresh.through) return this
        // Preserve observed zero-usage dates even when neither snapshot has counted sessions.
        val merged = fresh.copy(
            firstEvent = listOfNotNull(firstEvent ?: lastEvent, fresh.firstEvent).minOrNull(),
            lastEvent = listOfNotNull(lastEvent, fresh.lastEvent).maxOrNull(),
        )
        // A longer capture may still omit an app the user just excluded. Replace the
        // snapshot only if the refresh covers the saved sessions, otherwise append its tail.
        val byStart = fresh.sessions.associateBy { it.startMillis }
        val coversSaved = sessions.all { old ->
            val replacement = byStart[old.startMillis]
            replacement != null && replacement.packageName == old.packageName && replacement.endMillis >= old.endMillis
        }
        if (coversSaved) return merged
        val combined = sessions.toMutableList()
        fresh.sessions.forEach { it.clipped(through, fresh.through)?.let(combined::appendSession) }
        return merged.copy(sessions = combined)
    }
}

/** Private, backup-excluded files. Legacy summaries remain readable without granting session consent. */
internal class UsageHistory(private val directory: File) {
    private val marker get() = File(directory, "sessions-enabled")
    private val legacyMarker get() = File(directory, "enabled")
    val enabled get() = marker.isFile
    val hasHistory get() = enabled || legacyMarker.isFile || directory.list()?.isNotEmpty() == true

    fun enable() {
        Files.createDirectories(directory.toPath())
        marker.createNewFile()
    }

    fun clear() {
        Files.deleteIfExists(marker.toPath())
        if (!directory.deleteRecursively()) throw IOException("Unable to clear app history")
    }

    private fun legacy(day: LocalDate, excludedPackages: Set<String>): UsageTotals? {
        val file = File(directory, day.toString())
        if (!legacyMarker.isFile || !file.isFile) return null
        return DataInputStream(file.inputStream().buffered()).use { input ->
            val hours = List(24) { input.readLong() }
            val apps = buildMap {
                repeat(input.readInt()) { put(input.readUTF(), input.readLong()) }
            }
            val counted = apps.filterKeys { it !in excludedPackages }
            // There is no way to tell how much of each old hour belonged to excluded apps.
            UsageTotals(if (counted.size == apps.size) hours else emptyList(), counted)
        }
    }

    private fun file(start: Long) = File(directory, "${start / UTC_DAY_MS}.sessions")

    private fun read(start: Long): UsageSnapshot? {
        val file = file(start)
        if (!enabled || !file.isFile) return null
        return DataInputStream(file.inputStream().buffered()).use { input ->
            val through = input.readLong()
            val lastEvent = input.readLong().takeUnless { it == Long.MIN_VALUE }
            // Each row has two longs and a length-prefixed name, even for an empty name.
            val count = input.readInt()
            if (count < 0 || count > file.length() / 18) throw IOException("Invalid app usage record count")
            val sessions = List(count) {
                AppSession(input.readUTF(), input.readLong(), input.readLong())
            }
            // Older archives end after the last session.
            val firstEvent = if (input.available() >= 8) input.readLong().takeUnless { it == Long.MIN_VALUE } else null
            UsageSnapshot(through, sessions, lastEvent, firstEvent)
        }
    }

    private fun write(start: Long, snapshot: UsageSnapshot) {
        val temp = File(directory, "pending")
        DataOutputStream(temp.outputStream().buffered()).use { output ->
            output.writeLong(snapshot.through)
            output.writeLong(snapshot.lastEvent ?: Long.MIN_VALUE)
            output.writeInt(snapshot.sessions.size)
            for (session in snapshot.sessions) {
                output.writeUTF(session.packageName)
                output.writeLong(session.startMillis)
                output.writeLong(session.endMillis)
            }
            output.writeLong(snapshot.firstEvent ?: Long.MIN_VALUE)
        }
        Files.move(temp.toPath(), file(start).toPath(), StandardCopyOption.ATOMIC_MOVE)
    }

    /** At most one Android event query for a range. Already archived days don't need Android. */
    fun reports(
        first: LocalDate,
        last: LocalDate,
        zone: ZoneId,
        now: Long,
        excludedPackages: Set<String> = defaultUsageExclusions,
        selectedExclusions: Set<String> = emptySet(),
        query: (Long, Long) -> Map<Long, UsageSnapshot>,
    ): Map<LocalDate, UsageTotals> {
        // Built-ins are scrubbed on read. User choices hide earlier sessions reversibly,
        // while preventing new sessions for those apps from being saved.
        val hidden = excludedPackages + selectedExclusions
        val from = utcDayStart(first.atStartOfDay(zone).toInstant().toEpochMilli())
        val end = minOf(last.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli(), now)
        val snapshots = sortedMapOf<Long, UsageSnapshot>()
        val requested = mutableListOf<Long>()
        for (start in from until end step UTC_DAY_MS) {
            val saved = read(start)
            val cached = saved?.excluding(excludedPackages)
            if (cached != null && cached != saved) write(start, cached)
            if (cached != null) snapshots[start] = cached
            if (cached == null || cached.through < minOf(start + UTC_DAY_MS, now)) requested.add(start)
        }
        if (requested.isNotEmpty()) {
            val fresh = try {
                query(requested.first(), minOf(requested.last() + UTC_DAY_MS, now))
            } catch (error: IOException) {
                // An unavailable Android buffer should not hide a saved report when other days
                // of a requested week are missing. A revoked permission is never caught here.
                val dayStart = last.atStartOfDay(zone).toInstant().toEpochMilli()
                val cached = snapshots.values.any { part ->
                    part.sessions.any { it.startMillis < end && it.endMillis > dayStart } ||
                        listOfNotNull(part.firstEvent, part.lastEvent).any { it in dayStart until end }
                }
                if (!cached && legacy(last, hidden) == null) throw error
                emptyMap()
            }
            for (start in requested) {
                val capture = fresh[start]?.excluding(hidden) ?: continue
                val existing = snapshots[start]
                val combined = existing?.extend(capture) ?: capture
                if (enabled && existing != combined) write(start, combined)
                snapshots[start] = combined
            }
        }
        val sessions = snapshots.values.flatMap { it.sessions }
        val observedDays = snapshots.values.flatMap { listOfNotNull(it.firstEvent, it.lastEvent) }
            .map { Instant.ofEpochMilli(it).atZone(zone).toLocalDate() }.toSet()
        return generateSequence(first) { it.plusDays(1) }.takeWhile { it <= last }.associateWith { date ->
            val usage = usageForDay(date, zone, sessions, date in observedDays, hidden)
            // Old files contain no timestamps. Never invent sessions or mix two sources for one day.
            val stored = legacy(date, hidden)
            if (stored != null && (!usage.available || stored.totalMillis > usage.totalMillis)) stored else usage
        }
    }
}
