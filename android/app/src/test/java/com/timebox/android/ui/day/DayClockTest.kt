package com.timebox.android.ui.day

import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TimeBlock
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import org.junit.Assert.*
import org.junit.Test

class DayClockTest {
    private val london = ZoneId.of("Europe/London")
    private val spring = LocalDate.parse("2026-03-29")
    private val autumn = LocalDate.parse("2026-10-25")
    private val plan = TimeBlock(1, Lane.Planned, 1, "Drive", null, null, null, null, startMinute = 0, endMinute = 210)
    private fun day(date: LocalDate, block: TimeBlock) =
        Day(date, listOf(block), timezone = london.id, today = date, serverNowMinute = 600, elapsedRealtime = { 0L })

    @Test fun springDragAndBothDatesAgreeWithSavedInterval() {
        val sat = spring.minusDays(1)
        val before = plan.copy(startMinute = 1380, endMinute = 1410)
        val source = day(sat, before)
        val span = ColumnSpan(columnMinute(sat, 1380), columnMinute(spring, 150))
        val preview = landingLabel(before, source, listOf(source), realSpan(before, source), span)!!
        assertEquals("Sat 23:00 – Sun 02:30", preview.range)
        assertEquals("Clocks +1h", preview.change)
        assertEquals(150, preview.minutes)
        assertEquals("Clocks go forward 1h at 01:00. Elapsed time is 2h 30m.", preview.explanation)
        val saved = exactSave(before, source, span)!!
        val card = plan.copy(planStartAt = saved.startAt, planEndAt = saved.endAt, endMinute = 150)
        assertEquals(60, day(sat, card).laneTotals().planned)
        assertEquals(90, day(spring, card).laneTotals().planned)
        assertEquals(150, plannedLabel(day(spring, card), card, 0, 150)!!.minutes)
    }

    @Test fun secondOccurrenceHasItsOwnMarkAndElapsedTime() {
        val start = Instant.parse("2026-10-24T23:00:00Z")
        val first = ExactInterval(start, Instant.parse("2026-10-25T00:45:00Z")).label(london, autumn)
        val second = ExactInterval(start, Instant.parse("2026-10-25T01:45:00Z")).label(london, autumn)
        assertEquals("00:00 – 01:45", first.range)
        assertNull(first.change)
        assertEquals("00:00 – 01:45²", second.range)
        assertEquals(165, second.minutes)
        assertEquals("Clocks −1h", second.change)
        assertTrue(second.explanation!!.contains("second occurrence"))
    }

    @Test fun swipeResolvesGapsAndExplainsOverlaps() {
        val target = swipeClock(spring, 87, london)!!
        assertEquals("Sun · 01:27 is skipped → 02:27", target.hint)
        assertEquals(ScrollTarget(2, 60), swipeTarget(listOf(ColumnItem(1, 0, 1440)), 87, 1440f, 1, target.shift))
        assertEquals(SwipeClock(0, "Sun · 01:30 occurs twice · first occurrence"), swipeClock(autumn, 90, london))
        assertNull(swipeClock(spring.plusDays(1), 87, london))
    }

    @Test fun supportsHalfHourChanges() {
        val zone = ZoneId.of("Australia/Lord_Howe")
        val label = ExactInterval(Instant.parse("2026-10-03T15:00:00Z"), Instant.parse("2026-10-03T16:00:00Z")).label(zone)
        assertEquals("Clocks +30m", label.change)
        assertEquals(60, label.minutes)
        assertEquals(30, swipeClock(LocalDate.parse("2026-10-04"), 135, zone)!!.shift)
    }

    @Test fun ordinaryGridAndChangedSheetDoNotReuseSavedClockNotes() {
        val d = day(spring, plan)
        assertEquals(150, d.laneTotals().planned)
        assertEquals(150, plannedLabel(d, plan, 0, 210)!!.minutes)
        val changed = plannedLabel(d, plan, 180, 210)!!
        assertEquals(30, changed.minutes)
        assertNull(changed.explanation)
    }
}
