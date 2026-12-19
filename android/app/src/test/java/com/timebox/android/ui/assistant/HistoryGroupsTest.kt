package com.timebox.android.ui.assistant

import com.timebox.android.data.remote.ChangeHistoryEntry
import com.timebox.android.data.remote.ChangeSource
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Test

class HistoryGroupsTest {
    private val zone = ZoneId.of("Asia/Singapore")
    private val entry = ChangeHistoryEntry(
        1, "2026-12-17T01:19:07Z", ChangeSource.Mcp, "Added Planned Block “Dinner”",
        listOf("Time 2026-12-17 19:00 to 20:00. Task Type “Meals”."), true, null,
    )

    @Test fun ordersByScheduledDayAndTimeAndKeepsIndividualReviewState() {
        val sleep = entry.copy(id = 2, summary = "Added Planned Block “Sleep”",
            details = listOf("Time 2026-12-18 00:00 to 08:00."), needsReview = false)
        val late = entry.copy(id = 3, details = listOf("Time 2026-12-17 23:00 to 24:00."))
        val blocks = historyGroups(listOf(sleep, late, entry), zone).single().blocks
        assertEquals(listOf(1L, 3L, 2L), blocks.map { it.entry.id })
        assertEquals("23:00–24:00", blocks[1].time)
        assertEquals("Task Type “Meals”.", blocks.first().details)
        assertEquals(listOf(1L, 3L), blocks.filter { it.entry.canAcknowledge }.map { it.entry.id })
    }

    @Test fun boundariesAndUnknownFormatsPreserveSeparateChanges() {
        val other = entry.copy(id = 2, occurredAt = "2026-12-17T01:20:00Z")
        assertEquals(2, historyGroups(listOf(entry, other), zone).size)
        for (middle in listOf(entry.copy(source = ChangeSource.Manual), entry.copy(details = listOf("New format")),
            entry.copy(summary = "Removed Planned Block “Dinner”"), entry.copy(details = entry.details + "Another change"))) {
            val groups = historyGroups(listOf(entry, middle.copy(id = 2), entry.copy(id = 3)), zone)
            assertEquals(listOf(1, 0, 1), groups.map { it.blocks.size })
        }
    }
}
