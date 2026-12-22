package com.timebox.android.ui.day

import com.timebox.android.data.Lane
import com.timebox.android.ui.assistant.AssistantCard
import com.timebox.android.ui.assistant.AssistantExchange
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.*
import org.junit.Test
import java.time.LocalDate

class DayAnswerTest {
    private val card = AssistantCard.parse(Json.parseToJsonElement("""{
        "schema_version":2,"snapshot_id":"demo","date":"2026-12-14","reporting_timezone":"Asia/Singapore",
        "read_at":"2026-12-12T05:00:00Z","lane":"planned","recurring_not_materialized":true,
        "blocks":[{"id":42,"lane":"planned","start_at":"2026-12-14T02:00:00Z","end_at":"2026-12-14T03:00:00Z",
        "running":false,"duration_minutes":60,"minutes_in_date":60,"task_type":"Work","task_title":"Design review"}]}
    """).jsonObject)
    private val exchange = AssistantExchange("When is my design review?", status = "Complete", cards = listOf(card))

    @Test fun usesSavedIdentityAndReportingClock() {
        val answer = exchange.dayAnswer()!!
        val row = answer.rows.single()
        assertEquals(ArrivalTarget(42, Lane.Planned, LocalDate.of(2026, 12, 14), 600, 660, "Design review"), row.target)
        assertEquals("10:00–11:00", row.range)
        assertEquals("1h", row.duration)
        assertEquals(listOf("Future recurring work isn’t included."), answer.notes)
        assertNull(answer.countLabel)
    }

    @Test fun surfacesFilterCaveatsAndOverflowCount() {
        val block = card.blocks.single()
        val filtered = card.copy(
            filter = "Engineering/Backend",
            future = true,
            blocks = (1..4).map { index -> block.copy(blockId = index, title = "Block $index") },
        )
        val answer = exchange.copy(cards = listOf(filtered)).dayAnswer()!!
        assertEquals(
            listOf("Task Type: Engineering/Backend", "Future recurring work isn’t included."),
            answer.notes,
        )
        assertEquals("4 blocks", answer.countLabel)

        val todayCard = card.copy(filter = null, future = false, blocks = (1..3).map { block.copy(blockId = it) })
        val todayAnswer = exchange.copy(cards = listOf(todayCard)).dayAnswer()!!
        assertTrue(todayAnswer.notes.isEmpty())
        assertNull(todayAnswer.countLabel)
    }

    @Test fun onlyCompletedUnambiguousBlocksCanNavigate() {
        assertNull(exchange.copy(status = "").dayAnswer())
        assertNull(exchange.copy(answer = "Which time?").dayAnswer())
        assertNull(exchange.copy(cards = listOf(card, card)).dayAnswer())
        assertNull(exchange.copy(cards = listOf(card.copy(blocks = emptyList()))).dayAnswer())
        val legacy = card.copy(blocks = listOf(card.blocks.single().copy(blockId = null)))
        assertNull(exchange.copy(cards = listOf(legacy)).dayAnswer())
    }
}
