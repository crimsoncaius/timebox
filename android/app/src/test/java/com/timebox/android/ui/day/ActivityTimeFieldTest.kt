package com.timebox.android.ui.day

import com.timebox.android.data.label
import com.timebox.android.ui.battleplan.task
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Test

class ActivityTimeFieldTest {
    @Test fun `recent times drop seconds and keep their own date`() {
        val zone = ZoneId.of("Asia/Singapore")
        assertEquals(LocalDateTime.parse("2026-10-03T08:14"), recentTime(Instant.parse("2026-10-03T00:14:05Z"), 0, zone))
        assertEquals(LocalDateTime.parse("2026-10-02T23:57"), recentTime(Instant.parse("2026-10-02T16:02:30Z"), 5, zone))
    }

    @Test fun `recent times cross a skipped hour by elapsed time`() {
        val zone = ZoneId.of("America/New_York")
        assertEquals(LocalDateTime.parse("2026-03-08T01:40"), recentTime(Instant.parse("2026-03-08T07:10:00Z"), 30, zone))
    }

    @Test fun `planned times reject skipped minutes and check midnight on the following date`() {
        val zone = ZoneId.of("America/New_York")
        val day = LocalDate.parse("2026-03-08")
        assertEquals("That time doesn’t exist on this date", plannedTimeProblem(day, zone, 141))
        assertEquals(null, plannedTimeProblem(day, zone, 201))
        assertEquals(null, plannedTimeProblem(day, zone, 1440))
        assertEquals("That time doesn’t exist on this date",
            plannedTimeProblem(LocalDate.parse("2018-11-03"), ZoneId.of("America/Sao_Paulo"), 1440))
    }

    @Test fun `session tasks are named with their quota`() {
        val session = task(8).copy(title = "Session 1")
        assertEquals("Practice piano · Session 1", session.copy(parentTitle = "Practice piano").label)
        assertEquals("Session 1", session.copy(parentTitle = null).label)
    }
}
