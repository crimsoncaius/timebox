package com.timebox.android.ui.day

import com.timebox.android.data.ActualBlock
import com.timebox.android.data.ActualBlockDayProjection
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TimeBlock
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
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
        assertEquals(ScrollTarget(11, 1900), swipeTarget(items, lineY = 300, gridPx = grid, delta = 1))
        assertEquals(ScrollTarget(9, 1900), swipeTarget(items, lineY = 300, gridPx = grid, delta = -1))
        // Saturday carries a 60 px Reporting Day list above its grid, so 21:00 sits lower.
        val taller = listOf(ColumnItem(10, -1900, 2500), ColumnItem(11, 600, 2560))
        assertEquals(ScrollTarget(11, 1960), swipeTarget(taller, lineY = 300, gridPx = grid, delta = 1))
    }

    @Test
    fun swipeKeepsMidnightAtTheSameHeightAndStopsAtTheCalendarBounds() {
        val items = listOf(ColumnItem(0, -2300, 2500), ColumnItem(1, 200, 2500))
        assertEquals(ScrollTarget(2, -200), swipeTarget(items, 300, grid, 1))
        assertNull(swipeTarget(items, 100, grid, -1))
        assertNull(swipeTarget(listOf(ColumnItem(DAY_COLUMN_COUNT - 1, 0, 2500)), 300, grid, 1))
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
    fun edgeScrollStopsWhereTheHeldBlocksRoomEnds() {
        val step = 18f
        fun scroll(pointerY: Float, roomTop: Float, roomBottom: Float) = edgeScrollStep(pointerY, 1000f, 48f, step, roomTop, roomBottom)
        assertEquals(step, scroll(990f, -500f, 1500f))
        assertEquals(5f, scroll(990f, -500f, 1005f))
        assertEquals(0f, scroll(990f, -500f, 1000f))
        assertEquals(-step, scroll(10f, -500f, 1500f))
        assertEquals(-5f, scroll(10f, -5f, 1500f))
        assertEquals(0f, scroll(10f, 40f, 1500f))
        assertEquals(0f, scroll(500f, -500f, 1500f))
    }

    // Friday's item ends at viewport y 200; Saturday's 100 px divider runs to 300, where its grid starts.
    private val fri = dayColumnIndex(friday)
    private val around = listOf(ColumnItem(fri, -2300, 2500), ColumnItem(fri + 1, 200, 2500))
    private fun at(date: LocalDate, hour: Int, minute: Int = 0) = columnMinute(date, hour * 60 + minute)

    @Test
    fun theDividerBetweenTwoDatesCoversNoTime() {
        assertEquals(at(friday, 23, 30).toDouble(), columnMinuteAt(around, 150f, grid)!!, 1e-6)
        assertEquals(at(saturday, 0).toDouble(), columnMinuteAt(around, 250f, grid)!!, 1e-6)
        assertEquals(at(saturday, 1).toDouble(), columnMinuteAt(around, 400f, grid)!!, 1e-6)
        assertEquals(columnMinute(saturday, 0), columnMinute(friday, 1440))
        assertNull(columnMinuteAt(emptyList(), 150f, grid))
    }

    @Test
    fun aBlockEdgeAtMidnightClosesTheEarlierDateAndOpensTheLaterOne() {
        assertEquals(200f, columnEdgeY(around, at(saturday, 0), grid, isEnd = true))
        assertEquals(300f, columnEdgeY(around, at(saturday, 0), grid, isEnd = false))
        assertEquals(150f, columnEdgeY(around, at(friday, 23, 30), grid, isEnd = false))
        // Sunday is not laid out, so it is taken to be as tall as Saturday.
        assertEquals(2900f, columnEdgeY(around, at(saturday.plusDays(1), 1), grid, isEnd = false))
    }

    @Test
    fun aHeldBlockNamesTheWeekdayOfAnEdgeOnAnotherDate() {
        assertEquals("11:00 – 12:00", columnRangeLabel(ColumnSpan(at(friday, 11), at(friday, 12)), friday))
        assertEquals("23:00 – Sat 01:30", columnRangeLabel(ColumnSpan(at(friday, 23), at(saturday, 1, 30)), friday))
        assertEquals("Fri 23:00 – 01:30", columnRangeLabel(ColumnSpan(at(friday, 23), at(saturday, 1, 30)), saturday))
        assertEquals("22:00 – 24:00", columnRangeLabel(ColumnSpan(at(friday, 22), at(saturday, 0)), friday))
        assertEquals("Sat 00:00 – Sat 01:00", columnRangeLabel(ColumnSpan(at(saturday, 0), at(saturday, 1)), friday))
    }

    private val sunday = saturday.plusDays(1)
    private fun room(vararg occupied: ColumnSpan) = LaneRoom(ColumnSpan(at(friday, 0), at(sunday, 0)), occupied.toList(), 1)

    @Test
    fun aMoveCarriesTheBlockAcrossMidnightAndLandsInTheNearestGap() {
        val late = ColumnSpan(at(friday, 22), at(friday, 23))
        assertEquals(ColumnSpan(at(friday, 23, 30), at(saturday, 0, 30)).let { ColumnDrag(it, it) },
            resolveColumnDrag(DragMode.Move, late, 90, room()))
        // Saturday's first hour is taken, so the drop lands against it on Friday, the nearer gap.
        val blocked = resolveColumnDrag(DragMode.Move, late, 90, room(ColumnSpan(at(saturday, 0), at(saturday, 1))))
        assertEquals(ColumnSpan(at(friday, 23, 30), at(saturday, 0, 30)), blocked.card)
        assertEquals(ColumnSpan(at(friday, 23), at(saturday, 0)), blocked.landing)
        // The card stops at the room's edge rather than reaching a date whose blocks are unknown.
        assertEquals(ColumnSpan(at(saturday, 23), at(sunday, 0)), resolveColumnDrag(DragMode.Move, late, 3000, room()).card)
        assertNull(resolveColumnDrag(DragMode.Move, late, 60, room(ColumnSpan(at(friday, 0), at(sunday, 0)))).landing)
    }

    @Test
    fun aResizeCrossesMidnightUntilItsNeighbourOrTwentyFourHours() {
        val late = ColumnSpan(at(friday, 22), at(friday, 23))
        assertEquals(ColumnSpan(at(friday, 22), at(saturday, 1)),
            resolveColumnDrag(DragMode.ResizeEnd, late, 300, room(ColumnSpan(at(saturday, 1), at(saturday, 2)))).landing)
        val morning = ColumnSpan(at(friday, 10), at(friday, 11))
        assertEquals(ColumnSpan(at(friday, 10), at(saturday, 10)), resolveColumnDrag(DragMode.ResizeEnd, morning, 3000, room()).landing)
        val early = ColumnSpan(at(saturday, 0, 30), at(saturday, 2))
        assertEquals(ColumnSpan(at(friday, 23), at(saturday, 2)), resolveColumnDrag(DragMode.ResizeStart, early, -90, room()).landing)
        assertEquals(ColumnSpan(at(friday, 23, 30), at(saturday, 2)),
            resolveColumnDrag(DragMode.ResizeStart, early, -90, room(ColumnSpan(at(friday, 22), at(friday, 23, 30)))).landing)
        assertEquals(ColumnSpan(at(saturday, 1, 59), at(saturday, 2)), resolveColumnDrag(DragMode.ResizeStart, early, 600, room()).landing)
    }

    @Test
    fun aBlockAlreadyReachingAnUnloadedDateKeepsItsPlaceButReachesNoFurther() {
        // Only Friday has loaded, and the block runs 23:00 Friday to 01:00 Saturday.
        val room = LaneRoom(ColumnSpan(at(friday, 0), at(saturday, 0)), emptyList(), 1)
        val crossing = ColumnSpan(at(friday, 23), at(saturday, 1))
        assertEquals(ColumnDrag(crossing, crossing), resolveColumnDrag(DragMode.Move, crossing, 0, room))
        assertEquals(ColumnDrag(crossing, crossing), resolveColumnDrag(DragMode.Move, crossing, 30, room))
        assertEquals(crossing.shift(-30), resolveColumnDrag(DragMode.Move, crossing, -30, room).landing)
        assertEquals(crossing, resolveColumnDrag(DragMode.ResizeEnd, crossing, 60, room).landing)
        assertTrue(room.fits(crossing, ColumnSpan(at(friday, 23), at(saturday, 0, 30))))
        assertFalse(room.fits(crossing, crossing.shift(5)))
    }

    @Test
    fun aPlannedBlocksRoomIsTheLoadedDatesBesideItsCard() {
        // Singapore: crossing runs 23:00 Friday to 01:00 Saturday; morning 09:00 Friday; later 11:00 Saturday.
        val crossing = planned(Instant.parse("2026-12-18T15:00:00Z"), Instant.parse("2026-12-18T17:00:00Z"))
        val morning = planned(Instant.parse("2026-12-18T01:00:00Z"), Instant.parse("2026-12-18T02:00:00Z")).copy(id = 9)
        val later = planned(Instant.parse("2026-12-19T03:00:00Z"), Instant.parse("2026-12-19T04:00:00Z")).copy(id = 11)
        val actual = TimeBlock(-5, Lane.Actual, 1, "Writing", null, null, null, null, actualBlockId = 5, startMinute = 0, endMinute = 600)
        val days = mapOf(
            friday to day(friday, "Asia/Singapore", crossing, morning),
            saturday to day(saturday, "Asia/Singapore", crossing, later, actual),
        )
        // Thursday and Sunday have not loaded, so the room is Friday and Saturday.
        val room = laneRoom(days, friday, morning)
        assertEquals(ColumnSpan(at(friday, 0), at(sunday, 0)), room.bounds)
        // The block on both dates counts once, and the Actual lane never obstructs a plan.
        assertEquals(listOf(ColumnSpan(at(friday, 23), at(saturday, 1)), ColumnSpan(at(saturday, 11), at(saturday, 12))), room.occupied)
        assertEquals(realSpan(crossing, days.getValue(friday)), realSpan(crossing, days.getValue(saturday)))
        val original = realSpan(morning, days.getValue(friday))
        assertTrue(room.fits(original, ColumnSpan(at(saturday, 1), at(saturday, 2))))
        assertFalse(room.fits(original, ColumnSpan(at(saturday, 0, 30), at(saturday, 1, 30))))
        assertFalse(room.fits(original, ColumnSpan(at(saturday, 23), at(sunday, 0, 30))))
    }

    @Test
    fun anActualBlocksRoomReachesItsNeighboursButStopsAtNow() {
        // Singapore: an ended record from 22:30 Friday to 00:45 Saturday, and now is 11:40 on Saturday.
        val record = ActualBlock(5, 1, "Writing", null, null, null, null, Instant.parse("2026-12-18T14:30:00Z"), Instant.parse("2026-12-18T16:45:00Z"))
        val card = TimeBlock(-5, Lane.Actual, 1, "Writing", null, null, null, null, actualBlockId = 5, startMinute = 0, endMinute = 45)
        val today = day(saturday, "Asia/Singapore", card).copy(
            actualBlocks = listOf(ActualBlockDayProjection(record, saturday, 0, 45, 45)), serverNowMinute = 700)
        val room = laneRoom(mapOf(friday to day(friday, "Asia/Singapore").copy(today = saturday), saturday to today), saturday, card)
        assertEquals(ColumnSpan(at(friday, 0), at(saturday, 11, 40)), room.bounds)
        val original = realSpan(card, today)
        assertEquals(ColumnSpan(at(friday, 22, 30), at(saturday, 0, 45)), original)
        assertTrue(room.fits(original, original.shift(-60)))
        assertTrue(room.fits(original, ColumnSpan(original.start, at(saturday, 11, 40))))
        assertFalse(room.fits(original, ColumnSpan(original.start, at(saturday, 11, 45))))
    }

    @Test
    fun aCardFollowsItsBlocksSpanOntoEachDate() {
        val card = TimeBlock(-5, Lane.Actual, 1, "Writing", null, null, null, null, actualBlockId = 5, startMinute = 1350, endMinute = 1440)
        val span = ColumnSpan(at(friday, 23), at(saturday, 1))
        assertEquals(listOf(1380 to 1440), day(friday, "UTC", card).withCardSpan(card, span).blocks.map { it.startMinute to it.endMinute })
        assertEquals(listOf(0 to 60), day(saturday, "UTC").withCardSpan(card, span).blocks.map { it.startMinute to it.endMinute })
        assertTrue(day(friday, "UTC", card).withCardSpan(card, span.shift(60)).blocks.isEmpty())
    }

    @Test
    fun aGridPlanKeepsTheGridPatchWhileItStaysOnItsDate() {
        val plan = planned(Instant.parse("2026-12-18T02:00:00Z"), Instant.parse("2026-12-18T03:00:00Z"))
        val day = day(friday, "Asia/Singapore", plan)
        assertNull(exactSave(plan, day, ColumnSpan(at(friday, 11), at(friday, 12))))
        // A plan the local planner edited has no instants yet; its grid minutes stand in.
        val local = plan.copy(startMinute = 600, endMinute = 660, planStartAt = null, planEndAt = null)
        assertNull(exactSave(local, day(friday, "Asia/Singapore", local), ColumnSpan(at(friday, 23), at(saturday, 0))))
        assertEquals(
            ExactInterval(Instant.parse("2026-12-18T15:30:00Z"), Instant.parse("2026-12-18T16:30:00Z")),
            exactSave(local, day(friday, "Asia/Singapore", local), ColumnSpan(at(friday, 23, 30), at(saturday, 0, 30))),
        )
    }

    @Test
    fun aSingaporePlanSavesOneExactIntervalAcrossMidnightAndBack() {
        // 22:00 to 23:00 Friday, with seconds the move must keep.
        val plan = planned(Instant.parse("2026-12-18T14:00:30Z"), Instant.parse("2026-12-18T15:00:30Z"))
        val day = day(friday, "Asia/Singapore", plan)
        assertEquals(ColumnSpan(at(friday, 22), at(friday, 23)), realSpan(plan, day))
        assertEquals(
            ExactInterval(Instant.parse("2026-12-18T15:30:30Z"), Instant.parse("2026-12-18T16:30:30Z")),
            exactSave(plan, day, ColumnSpan(at(friday, 23, 30), at(saturday, 0, 30))),
        )
        // Resizing the end leaves the start's instant alone.
        assertEquals(
            ExactInterval(Instant.parse("2026-12-18T14:00:30Z"), Instant.parse("2026-12-18T18:00:30Z")),
            exactSave(plan, day, ColumnSpan(at(friday, 22), at(saturday, 2))),
        )
        // A crossing plan moved back onto one date stays exact, since its card was only part of it.
        val crossing = planned(Instant.parse("2026-12-18T15:30:00Z"), Instant.parse("2026-12-18T16:30:00Z"))
        assertEquals(
            ExactInterval(Instant.parse("2026-12-18T14:00:00Z"), Instant.parse("2026-12-18T15:00:00Z")),
            exactSave(crossing, day(saturday, "Asia/Singapore", crossing), ColumnSpan(at(friday, 22), at(friday, 23))),
        )
    }

    @Test
    fun aLondonPlanIntoTheTwentyThreeHourDateUsesItsWallClock() {
        // 28 March 22:00 to 23:00 GMT. On 29 March London skips 01:00 to 02:00.
        val saturday = LocalDate.parse("2026-03-28")
        val sunday = saturday.plusDays(1)
        val plan = planned(Instant.parse("2026-03-28T22:00:00Z"), Instant.parse("2026-03-28T23:00:00Z"))
        val day = day(saturday, "Europe/London", plan)
        // Five wall-clock hours later is 03:00 BST, four hours of elapsed time.
        assertEquals(
            ExactInterval(Instant.parse("2026-03-28T22:00:00Z"), Instant.parse("2026-03-29T02:00:00Z")),
            exactSave(plan, day, ColumnSpan(columnMinute(saturday, 22 * 60), columnMinute(sunday, 3 * 60))),
        )
        // A wall time the clocks skip moves forward by the gap, as the backend reads a grid minute.
        assertEquals(
            ExactInterval(Instant.parse("2026-03-28T22:00:00Z"), Instant.parse("2026-03-29T01:30:00Z")),
            exactSave(plan, day, ColumnSpan(columnMinute(saturday, 22 * 60), columnMinute(sunday, 90))),
        )
    }

    @Test
    fun aLondonPlanIntoTheTwentyFiveHourDateUsesItsWallClock() {
        // 24 October 23:00 BST to 23:30 BST. On 25 October London repeats 01:00 to 02:00.
        val saturday = LocalDate.parse("2026-10-24")
        val sunday = saturday.plusDays(1)
        val plan = planned(Instant.parse("2026-10-24T22:00:00Z"), Instant.parse("2026-10-24T22:30:00Z"))
        val day = day(saturday, "Europe/London", plan)
        // 03:00 GMT is four wall-clock hours on but five elapsed ones.
        assertEquals(
            ExactInterval(Instant.parse("2026-10-24T22:00:00Z"), Instant.parse("2026-10-25T03:00:00Z")),
            exactSave(plan, day, ColumnSpan(columnMinute(saturday, 23 * 60), columnMinute(sunday, 3 * 60))),
        )
        // A wall time that happens twice takes its first occurrence, as the backend does.
        assertEquals(
            ExactInterval(Instant.parse("2026-10-24T22:00:00Z"), Instant.parse("2026-10-25T00:30:00Z")),
            exactSave(plan, day, ColumnSpan(columnMinute(saturday, 23 * 60), columnMinute(sunday, 90))),
        )
    }

    @Test
    fun aSavedIntervalRepaintsEachDateAsTheServerProjectsIt() {
        val plan = planned(Instant.parse("2026-12-18T14:00:00Z"), Instant.parse("2026-12-18T15:00:00Z")).copy(startMinute = 1320, endMinute = 1380)
        val start = Instant.parse("2026-12-18T15:30:00Z")
        val end = Instant.parse("2026-12-18T16:30:00Z")
        val fri = day(friday, "Asia/Singapore", plan).withPlannedInterval(plan, start, end).blocks.single()
        assertEquals(listOf(1410, 1440), listOf(fri.startMinute, fri.endMinute))
        assertEquals(start, fri.planStartAt)
        assertEquals(60.0, fri.preciseDurationMinutes!!, 1e-9)
        val sat = day(saturday, "Asia/Singapore").withPlannedInterval(plan, start, end).blocks.single()
        assertEquals(listOf(0, 30), listOf(sat.startMinute, sat.endMinute))
        assertEquals(MidnightContinuation(true, false, "Fri 23:30 – 00:30"), midnightContinuation(sat, day(saturday, "Asia/Singapore", sat)))
        // Moved wholly onto Saturday, the block leaves Friday; a refused save puts its card back.
        val gone = day(friday, "Asia/Singapore", plan).withPlannedInterval(plan, Instant.parse("2026-12-18T17:00:00Z"), Instant.parse("2026-12-18T18:00:00Z"))
        assertTrue(gone.blocks.isEmpty())
        assertEquals(listOf(plan), gone.withCardOf(plan.id, day(friday, "Asia/Singapore", plan)).blocks)
    }

    @Test
    fun midnightRuleAnnouncesTheNewDateForScreenReaders() {
        assertEquals("Saturday 19 December \u00B7 Today", dateDividerTitle(saturday, today = saturday))
        assertEquals("Saturday 19 December", dateDividerTitle(saturday, today = friday))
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
