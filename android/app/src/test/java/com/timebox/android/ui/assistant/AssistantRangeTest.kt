package com.timebox.android.ui.assistant

import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TimeBlock
import java.time.LocalDate
import org.junit.Assert.*
import org.junit.Test

class AssistantRangeTest {
    private val date = LocalDate.of(2026, 12, 20)
    private val draft = AssistantRange("Gym", date, 540, 600)
    private fun block(start: Int, end: Int, lane: Lane = Lane.Planned) =
        TimeBlock(start, lane, 1, "Reading", null, null, null, null, startMinute = start, endMinute = end)
    private val day = Day(date, listOf(block(630, 645), block(600, 630), block(540, 600, Lane.Actual)),
        timezone = "Asia/Singapore", today = date, serverNowMinute = null, capturedAtElapsedMillis = 0L)

    @Test fun movingAndResizingRespectDayBoundaries() {
        assertEquals(0, draft.shift(RangePart.Move, -900).start)
        assertEquals(1380, draft.shift(RangePart.Move, 900).start)
        assertEquals(599, draft.shift(RangePart.Start, 90).start)
        assertEquals(541, draft.shift(RangePart.End, -90).end)
        assertEquals(1440, draft.shift(RangePart.End, 900).end)
        assertEquals(draft, AssistantRange.parse(draft.wire()))
    }

    @Test fun wheelsRollAcrossHoursAndPreserveDurationOnlyWhenMovingStart() {
        val earlier = draft.wheelStep(true, -5)
        assertEquals(draft.copy(start = 535, end = 595), earlier)
        assertEquals(draft, earlier.wheelStep(true, 5))
        assertEquals(draft.copy(end = 605), draft.wheelStep(false, 5))
        assertEquals(draft.copy(end = 660), draft.wheelStep(false, 60))
    }

    @Test fun wheelLimitsKeepTheRangeOnOneDayAndNeverInvertIt() {
        assertEquals(0, draft.move(0).wheelStep(true, -60).start)
        assertEquals(draft.move(1380), draft.move(1380).wheelStep(true, 5))
        assertEquals(1440, draft.move(1375).wheelStep(false, 60).end)
        assertEquals(545, draft.wheelStep(false, -60).end)
        val short = draft.copy(end = 541)
        assertEquals(short, short.wheelStep(false, -5))
    }

    @Test fun onlyOverlappingPlansOnTheTargetDateConflict() {
        assertNull(draft.conflict(day))
        val overlapping = draft.move(575)
        assertNotNull(overlapping.conflict(day))
        assertNull(overlapping.conflict(day.copy(date = date.minusDays(1))))
        assertEquals(draft.move(645), overlapping.nextFree(day))
        assertNull(overlapping.nextFree(day.copy(blocks = listOf(block(600, 1440)))))
        assertEquals("Schedule Gym on 2026-12-20 from 10:45 to 11:45. Keep other blocks unchanged.",
            overlapping.nextFree(day)?.reply())
    }
}
