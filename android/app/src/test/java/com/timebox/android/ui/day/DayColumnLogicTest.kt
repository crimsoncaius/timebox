package com.timebox.android.ui.day

import com.timebox.android.data.ActualBlock
import com.timebox.android.data.ActualBlockDayProjection
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TimeBlock
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.Instant
import java.time.LocalDate

class DayColumnLogicTest {
    // 100 px per hour: a 100 px header above a 2400 px grid.
    private val grid = 2400f
    private val friday = LocalDate.parse("2026-12-18")
    private val saturday = friday.plusDays(1)

    @Test
    fun datesAndItemIndexesRoundTripAndNeighboursAreAdjacent() {
        val index = dayColumnIndex(saturday)
        assertEquals(saturday, dayColumnDate(index))
        assertEquals(index - 1, dayColumnIndex(friday))
        assertEquals(LocalDate.parse("2028-03-01"), dayColumnDate(dayColumnIndex(LocalDate.parse("2028-02-29")) + 1))
    }

    @Test
    fun readingLinePicksTheDateItFallsInAndTheNearestBetweenItems() {
        val items = listOf(ColumnItem(10, -2300, 2500), ColumnItem(11, 200, 2500))
        assertEquals(10, itemAtReadingLine(items, 199)?.index)
        assertEquals(11, itemAtReadingLine(items, 200)?.index)
        assertEquals(11, itemAtReadingLine(listOf(ColumnItem(11, 300, 2500)), 250)?.index)
        assertNull(itemAtReadingLine(emptyList(), 300))
    }

    @Test
    fun swipeScrollsOneItemToTheSameClockTime() {
        // The reading line at 300 px sits 2200 px into Friday: 21:00.
        val items = listOf(ColumnItem(10, -1900, 2500), ColumnItem(11, 600, 2500))
        assertEquals(2500f, sameClockScrollDistance(items, lineY = 300, gridPx = grid, delta = 1))
        assertEquals(-2500f, sameClockScrollDistance(items, lineY = 300, gridPx = grid, delta = -1))
        // Saturday carries a 60 px Reporting Day list above its grid, so 21:00 sits lower.
        val taller = listOf(ColumnItem(10, -1900, 2500), ColumnItem(11, 600, 2560))
        assertEquals(2560f, sameClockScrollDistance(taller, lineY = 300, gridPx = grid, delta = 1))
    }

    @Test
    fun zoomKeepsTheClockTimeUnderTheReadingLine() {
        // 21:00 under the line; doubling the grid puts 21:00 at 100 + 4200 px into the item.
        val anchor = clockAnchor(listOf(ColumnItem(10, -1900, 2500)), lineY = 300, gridPx = grid)
        assertEquals(ScrollTarget(10, 100 + 4200 - 300), anchor?.target(gridPx = 2 * grid, lineY = 300))
        assertEquals(ScrollTarget(10, 100 + 1050 - 300), anchor?.target(gridPx = grid / 2, lineY = 300))
    }

    @Test
    fun navigationPutsTheOpeningMinuteAtTheReadingLineAndKeepsThatDateShown() {
        val now = navigationTarget(saturday, InitialScroll(10 * 60, oneThirdDown = true), 100f, grid, lineY = 300, headroomPx = 24)
        assertEquals(ScrollTarget(dayColumnIndex(saturday), 100 + 1000 - 300), now)
        val firstBlock = navigationTarget(saturday, InitialScroll(8 * 60, oneThirdDown = false), 100f, grid, lineY = 300, headroomPx = 24)
        assertEquals(100 + 800 - 24, firstBlock.offset)
        // A first block at 23:45 cannot push the reading line into Sunday.
        val late = navigationTarget(saturday, InitialScroll(23 * 60 + 45, oneThirdDown = false), 100f, grid, lineY = 300, headroomPx = 24)
        assertEquals(2500 - 300 - 1, late.offset)
    }

    @Test
    fun edgeScrollStopsAtTheDraggedDatesOwnEdges() {
        val step = 18f
        fun scroll(pointerY: Float, item: ColumnItem?) = edgeScrollStep(pointerY, 0f, 1000f, 48f, step, item)
        assertEquals(step, scroll(990f, ColumnItem(11, -500, 2500)))
        assertEquals(5f, scroll(990f, ColumnItem(11, -1495, 2500)))
        assertEquals(0f, scroll(990f, ColumnItem(11, -1500, 2500)))
        assertEquals(-step, scroll(10f, ColumnItem(11, -500, 2500)))
        assertEquals(-5f, scroll(10f, ColumnItem(11, -5, 2500)))
        assertEquals(0f, scroll(10f, ColumnItem(11, 40, 2500)))
        assertEquals(0f, scroll(500f, ColumnItem(11, -500, 2500)))
        assertEquals(0f, scroll(990f, null))
    }

    @Test
    fun dividerNamesTheDateAndTheChipNamesTheDateThatEnded() {
        assertEquals("Saturday 19 December \u00B7 Today", dateDividerTitle(saturday, today = saturday))
        assertEquals("Saturday 19 December", dateDividerTitle(saturday, today = friday))
        assertEquals("Fri \u00B7 Planned 6h \u00B7 Actual 4h 35m", endedDateChip(friday, LaneTotals(360, 275)))
        assertEquals("Fri \u00B7 Actual 4h 35m", endedDateChip(friday, LaneTotals(0, 275)))
        assertNull(endedDateChip(friday, null))
        assertNull(endedDateChip(friday, LaneTotals(0, 0)))
    }

    @Test
    fun aPlanAcrossMidnightContinuesIntoTheNextDateAndFromThePreviousOne() {
        // Singapore has no DST: 22:30 Fri to 00:45 Sat local.
        val plan = planned(Instant.parse("2026-12-18T14:30:00Z"), Instant.parse("2026-12-18T16:45:00Z"))
        assertEquals(
            MidnightContinuation(fromPrevious = false, intoNext = true, range = "22:30 \u2013 Sat 00:45"),
            midnightContinuation(plan, day(friday, "Asia/Singapore", plan)),
        )
        assertEquals(
            MidnightContinuation(fromPrevious = true, intoNext = false, range = "Fri 22:30 \u2013 00:45"),
            midnightContinuation(plan, day(saturday, "Asia/Singapore", plan)),
        )
        val sameDay = planned(Instant.parse("2026-12-18T02:00:00Z"), Instant.parse("2026-12-18T03:00:00Z"))
        assertNull(midnightContinuation(sameDay, day(friday, "Asia/Singapore", sameDay)))
    }

    @Test
    fun aTwentyThreeHourDateEndsAtItsOwnMidnight() {
        // London springs forward on 29 March 2026, so that date ends at 23:00 UTC.
        val date = LocalDate.parse("2026-03-29")
        val crossing = planned(Instant.parse("2026-03-29T22:30:00Z"), Instant.parse("2026-03-29T23:30:00Z"))
        assertEquals(
            MidnightContinuation(fromPrevious = false, intoNext = true, range = "23:30 \u2013 Mon 00:30"),
            midnightContinuation(crossing, day(date, "Europe/London", crossing)),
        )
        val beforeMidnight = planned(Instant.parse("2026-03-29T22:00:00Z"), Instant.parse("2026-03-29T23:00:00Z"))
        assertNull(midnightContinuation(beforeMidnight, day(date, "Europe/London", beforeMidnight)))
    }

    @Test
    fun aTwentyFiveHourDateEndsAtItsOwnMidnight() {
        // London falls back on 25 October 2026, so that date runs from 23:00 UTC on the 24th to midnight UTC.
        val date = LocalDate.parse("2026-10-25")
        val lateEvening = planned(Instant.parse("2026-10-25T23:10:00Z"), Instant.parse("2026-10-25T23:50:00Z"))
        assertNull(midnightContinuation(lateEvening, day(date, "Europe/London", lateEvening)))
        val crossing = planned(Instant.parse("2026-10-25T23:30:00Z"), Instant.parse("2026-10-26T00:30:00Z"))
        assertEquals(
            MidnightContinuation(fromPrevious = false, intoNext = true, range = "23:30 \u2013 Mon 00:30"),
            midnightContinuation(crossing, day(date, "Europe/London", crossing)),
        )
        val fromSaturday = planned(Instant.parse("2026-10-24T22:30:00Z"), Instant.parse("2026-10-24T23:30:00Z"))
        assertEquals(
            MidnightContinuation(fromPrevious = true, intoNext = false, range = "Sat 23:30 \u2013 00:30"),
            midnightContinuation(fromSaturday, day(date, "Europe/London", fromSaturday)),
        )
    }

    @Test
    fun aRunningActualFromThePreviousDateContinuesOnBothCards() {
        val running = ActualBlock(5, 1, "Writing", null, null, null, null, Instant.parse("2026-12-18T14:30:00Z"), endAt = null)
        val card = TimeBlock(-5, Lane.Actual, 1, "Writing", null, null, null, null, actualBlockId = 5, startMinute = 0, endMinute = 45)
        fun on(date: LocalDate) = Day(
            date, listOf(card), listOf(ActualBlockDayProjection(running, date, 0, 45, 45)),
            timezone = "Asia/Singapore", today = saturday, serverNowMinute = 45, elapsedRealtime = { 0L },
        )
        assertEquals(MidnightContinuation(true, false, "Fri 22:30 \u2013 now"), midnightContinuation(card, on(saturday)))
        assertEquals(MidnightContinuation(false, true, "22:30 \u2013 now"), midnightContinuation(card, on(friday)))
    }

    private fun planned(start: Instant, end: Instant) = TimeBlock(
        id = 8, lane = Lane.Planned, taskTypeId = 1, taskTypeName = "Writing", taskId = null, task = null,
        note = null, plannedBlockId = null, startMinute = 0, endMinute = 60, planStartAt = start, planEndAt = end,
    )

    @Test
    fun `a sheet names its date only when it differs from the date at the reading line`() {
        val saturday = LocalDate.of(2026, 12, 19)
        assertEquals("Planned block", sheetKicker("Planned block", saturday, saturday))
        assertEquals("Planned block \u00B7 New \u00B7 Sun 20 Dec", sheetKicker("Planned block \u00B7 New", saturday.plusDays(1), saturday))
    }

    private fun day(date: LocalDate, zone: String, vararg blocks: TimeBlock) = Day(
        date = date, blocks = blocks.toList(), timezone = zone, today = date, serverNowMinute = null, elapsedRealtime = { 0L },
    )
}
