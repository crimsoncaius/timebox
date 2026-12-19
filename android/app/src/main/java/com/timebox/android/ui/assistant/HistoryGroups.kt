package com.timebox.android.ui.assistant

import com.timebox.android.data.remote.ChangeHistoryEntry
import com.timebox.android.data.remote.ChangeSource
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.temporal.ChronoUnit

internal data class HistoryBlock(
    val entry: ChangeHistoryEntry,
    val day: LocalDate,
    val time: String,
    val name: String,
    val details: String,
)

internal data class HistoryGroup(
    val entry: ChangeHistoryEntry,
    val blocks: List<HistoryBlock> = emptyList(),
)

// Older servers expose only rendered history. Keep unrecognized records intact.
private val addition = Regex("Added Planned Block “(.+)”")
private val interval = Regex("""Time (\d{4}-\d{2}-\d{2}) (\d\d:\d\d) to (\d\d:\d\d)\.(.*)""")

private fun ChangeHistoryEntry.plannedAddition(): HistoryBlock? {
    if (source != ChangeSource.Mcp || reviewId != null || attemptStatus != null) return null
    val name = addition.matchEntire(summary)?.groupValues?.get(1) ?: return null
    val (date, start, end, rest) = interval.matchEntire(details.singleOrNull() ?: return null)?.destructured ?: return null
    val day = runCatching { LocalDate.parse(date) }.getOrNull() ?: return null
    return HistoryBlock(this, day, "$start–$end", name, rest.trim())
}

internal fun historyGroups(entries: List<ChangeHistoryEntry>, zone: ZoneId): List<HistoryGroup> = buildList {
    // A minute is a display bucket, not a transaction. Never infer acknowledgements from it.
    var index = 0
    while (index < entries.size) {
        val first = entries[index++]
        val block = first.plannedAddition()
        if (block == null) {
            add(HistoryGroup(first))
            continue
        }
        val minute = Instant.parse(first.occurredAt).atZone(zone).truncatedTo(ChronoUnit.MINUTES)
        val blocks = mutableListOf(block)
        while (index < entries.size) {
            val next = entries[index]
            if (Instant.parse(next.occurredAt).atZone(zone).truncatedTo(ChronoUnit.MINUTES) != minute) break
            blocks += next.plannedAddition() ?: break
            index++
        }
        add(HistoryGroup(first, blocks.sortedWith(compareBy({ it.day }, { it.time }))))
    }
}
