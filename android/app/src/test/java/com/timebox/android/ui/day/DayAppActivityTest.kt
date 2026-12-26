package com.timebox.android.ui.day

import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.unit.Density
import com.timebox.android.data.Lane
import com.timebox.android.ui.chronicle.AppSession
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Test

class DayAppActivityTest {
    @Test fun onlyThePortionOfASessionInsideTheDraftCounts() {
        val sessions = listOf(
            AppSession("maps", 100, 300), AppSession("slack", 300, 500),
            AppSession("chrome", 500, 900), AppSession("mail", 900, 1200),
        )
        assertEquals(
            listOf(AppSession("slack", 300, 500), AppSession("chrome", 500, 750)),
            clippedSessions(sessions, 300, 750),
        )
        assertEquals(listOf(AppSession("chrome", 600, 900)), clippedSessions(sessions, 600, 900))
    }

    @Test fun sessionCrossingASkippedOrRepeatedHourHasTwoWallClockSegments() {
        fun marks(start: String): List<UsageMark> {
            val at = Instant.parse(start).toEpochMilli()
            return usageMarks(listOf(AppSession("maps", at, at + 1_800_000)), ZoneId.of("America/New_York"))
        }
        assertEquals(listOf(UsageMark(0, 105f, 15f), UsageMark(0, 180f, 15f)), marks("2026-03-08T06:45:00Z"))
        assertEquals(listOf(UsageMark(0, 105f, 15f), UsageMark(0, 60f, 15f)), marks("2026-11-01T05:45:00Z"))
    }

    @Test fun draftAndAssistantGeometryReserveTheSpaceForTheNeutralLane() {
        val date = LocalDate.of(2026, 12, 25)
        val block = ArrivalTarget(1, Lane.Actual, date, 60, 120, "Work")
        // Gutter 44 + three gaps of 6 + two lanes of 100 + 81 for apps.
        val bounds = block.bounds(Rect(0f, 0f, 343f, 1440f), Density(1f), apps = true)
        assertEquals(159f, bounds.left, .01f)
        assertEquals(253f, bounds.right, .01f)
        assertEquals(60f, bounds.top, .01f)
    }
}
