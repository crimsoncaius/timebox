package com.timebox.android.data

import com.timebox.android.ui.day.ActivityTimeValue
import java.time.Duration
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId
import org.junit.Assert.*
import org.junit.Test

class ReportingTimeTest {
    @Test fun changingReportingZoneRegroupsTravelDatesWithoutChangingElapsedTimeAtDst() {
        val home = ZoneId.of("America/New_York")
        val away = ZoneId.of("America/Los_Angeles")
        val start = Instant.parse("2025-11-02T05:30:00Z")
        val end = Instant.parse("2025-11-02T06:30:00Z")
        val first = ActivityTimeValue.from(start, home)
        val second = ActivityTimeValue.from(end, home)
        assertEquals("2025-11-02T01:30", first.local)
        assertEquals(first.local, second.local)
        assertEquals(ReportingTime.Occurrence.Earlier, first.occurrence)
        assertEquals(ReportingTime.Occurrence.Later, second.occurrence)
        assertEquals("2025-11-01T22:30", ActivityTimeValue.from(start, away).local)
        assertEquals(60L, Duration.between(first.resolve(away), second.resolve(away)).toMinutes())
    }

    @Test fun repeatedTimeRequiresChoiceAndGapIsRejected() {
        val zone = ZoneId.of("America/New_York")
        val repeated = LocalDateTime.parse("2025-11-02T01:30")
        assertEquals(listOf("2025-11-02T05:30:00Z", "2025-11-02T06:30:00Z"), ReportingTime.candidates(repeated, zone).map { it.toString() })
        assertThrows(IllegalArgumentException::class.java) { ReportingTime.resolve(repeated, zone) }
        assertEquals("2025-11-02T06:30:00Z", ReportingTime.resolve(repeated, zone, ReportingTime.Occurrence.Later).toString())
        assertThrows(IllegalArgumentException::class.java) { ReportingTime.resolve(LocalDateTime.parse("2026-03-08T02:30"), zone) }
    }
}
