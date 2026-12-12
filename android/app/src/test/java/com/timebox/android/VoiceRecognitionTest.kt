package com.timebox.android

import com.timebox.android.data.remote.ActivitySnapshotDto
import com.timebox.android.data.remote.ActualBlockDto
import com.timebox.android.data.remote.LinkedTaskDto
import com.timebox.android.data.remote.TaskTypeDto
import com.timebox.android.ui.assistant.AssistantPage
import com.timebox.android.ui.assistant.AssistantScreenContext
import org.junit.Assert.*
import org.junit.Test

class VoiceRecognitionTest {
    @Test fun hintsPrioritizeVisibleAndCurrentNamesWithoutNotesOrDuplicates() {
        val type = TaskTypeDto(1, "Work / Programming")
        val block = ActualBlockDto(1, 1, type, task = LinkedTaskDto(3, "Fix sync", "open"),
            name = "Grokbot", note = "private note", startAt = "", createdAt = "", updatedAt = "")
        val snapshot = ActivitySnapshotDto(cursor = 0, serverAt = "", reportingTimezone = "UTC",
            current = block, records = listOf(block), taskTypes = listOf(type, TaskTypeDto(2, "unspecified"),
                TaskTypeDto(3, "x".repeat(65)), TaskTypeDto(4, "two\nlines")) + (5..100).map { TaskTypeDto(it, "Type $it") })
        val screen = AssistantScreenContext(AssistantPage.habits, habits = listOf(
            AssistantScreenContext.Row(1, " Creatine "), AssistantScreenContext.Row(2, "TIMEBOX")))
        val hints = personalVoiceHints(snapshot, screen)
        assertEquals(40, hints.size)
        assertTrue(hints.containsAll(listOf("Timebox", "Creatine", "Programming", "Grokbot", "Fix sync")))
        assertEquals(hints.size, hints.distinctBy { it.lowercase() }.size)
        assertFalse(hints.any { it == block.note || it == "unspecified" || it.length > 64 || '\n' in it })
        assertTrue(personalVoiceHints(null, null).contains("Ask Timebox"))
    }

    @Test fun closeScoresAllowAnAttestedNameButNeverInventOne() {
        val options = listOf("Ask time box what am I tracking", "Ask Timebox what am I tracking")
        assertEquals(options.last(), selectTranscript(options, floatArrayOf(.75f, .70f), listOf("Timebox")))
        val names = listOf("track task Grok bot", "track task Grokbot")
        assertEquals(names.last(), selectTranscript(names, floatArrayOf(.75f, .73f), listOf("Grokbot")))
        assertEquals(names.first(), selectTranscript(names, floatArrayOf(.75f, .73f), listOf("Other")))
        assertEquals(names.first(), selectTranscript(names.take(1), floatArrayOf(.75f), listOf("Grokbot")))
    }

    @Test fun absentInvalidOrDistantScoresKeepTheOriginalAndSilenceNeverExecutes() {
        val options = listOf("time box", "Timebox")
        for (scores in listOf(null, floatArrayOf(), floatArrayOf(.8f), floatArrayOf(-1f, -1f),
                floatArrayOf(.9f, .2f), floatArrayOf(.9f, Float.NaN))) {
            assertEquals("time box", selectTranscript(options, scores, listOf("Timebox")))
        }
        assertNull(selectTranscript(listOf(" ", "stop"), floatArrayOf(.8f, .8f), emptyList()))
        assertNull(selectTranscript(emptyList(), null, emptyList()))
    }

    @Test fun alternativesCannotChangeWordsTimingOrNegation() {
        val first = "do not track task time box 15 minutes ago"
        val results = listOf(first, "do not track task Timebox 50 minutes ago", "track task Timebox 15 minutes ago",
            "do not stop task Timebox 15 minutes ago", "do not track task Timebox now")
        assertEquals(first, selectTranscript(results, FloatArray(5) { .7f }, listOf("Timebox")))
        assertEquals("task not done", selectTranscript(listOf("task not done", "task notdone"),
            floatArrayOf(.7f, .7f), listOf("notdone")))
    }
}
