package com.timebox.android.data

import com.timebox.android.data.remote.BattleTaskListDto
import com.timebox.android.data.remote.DayDto
import com.timebox.android.data.remote.DayMetaDto
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PreparedWindowTest {
    private val meta = DayMetaDto("UTC", "2026-12-11", "2026-12-11T00:00:00Z")
    private val window = BattlePlanDiskState(
        revision = 7,
        tasks = BattleTaskListDto(emptyList(), "UTC", "2026-12-11T00:00:00Z"),
        capturedAt = "2026-12-11T00:00:01Z",
        days = listOf(DayDto(date = "2026-12-11", timeBlocks = emptyList(), meta = meta)),
        recurring = mapOf("2026-12-11" to emptyList()),
    )
    private val prepared = PreparedWindow(window, emptyList(), emptyList(), BattlePlanDatabase.PreparedSnapshot(byteArrayOf(1)))

    private fun committed() = BattlePlanDiskState(
        revision = window.revision, tasks = window.tasks, days = window.days, recurring = window.recurring,
        onlineBlocks = window.onlineBlocks, capturedAt = window.capturedAt,
        projects = prepared.window.projects, taskTypes = prepared.window.taskTypes,
        operations = listOf(BattlePlanRecord("queued", 1, "Title", "Old", "2026-12-11T00:00:00Z")),
    )

    @Test fun `prepared ciphertext applies only to the exact confirmed window`() {
        // Queue fields are stored separately and never invalidate the prepared window.
        assertTrue(prepared.matches(committed()))
        // An equal but different Task list, a different revision or capture time must re-encode.
        assertFalse(prepared.matches(committed().copy(tasks = window.tasks!!.copy())))
        assertFalse(prepared.matches(committed().copy(revision = 8)))
        assertFalse(prepared.matches(committed().copy(capturedAt = "2026-12-11T00:00:02Z")))
        assertFalse(prepared.matches(committed().copy(days = window.days.toList())))
    }
}
