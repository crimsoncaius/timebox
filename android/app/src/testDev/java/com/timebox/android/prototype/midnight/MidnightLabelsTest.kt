package com.timebox.android.prototype.midnight

// PROTOTYPE (#142), throwaway: the DST label rules concept A shows in the block, card, finger readout and swipe hint.

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

class MidnightLabelsTest {
    private fun at(s: String) = Instant.parse(s)

    @Test fun springForwardSpanSaysWhyTheClockDifferenceIsWrong() {
        // Sun 00:00 GMT → Sun 03:30 BST: 3h 30m by the clock, 2h 30m elapsed.
        val a = at("2026-03-29T00:00:00Z"); val b = at("2026-03-29T02:30:00Z")
        assertEquals("Sun 00:00 → 03:30", "${a.date().weekday()} ${clock(a)} → ${clock(b)}")
        assertEquals("2h 30m · clocks go forward 1h at 01:00", span(a, b))
        assertEquals("2h 30m · clocks +1h", span(a, b, short = true))
    }

    @Test fun fallBackSpanSaysClocksGoBack() {
        val a = at("2026-10-24T22:00:00Z"); val b = at("2026-10-25T01:45:00Z") // Sat 23:00 BST → Sun 01:45² GMT
        assertEquals("01:45²", clock(b))
        assertEquals("3h 45m · clocks go back 1h at 02:00", span(a, b))
        assertEquals("clocks −1h", clockChange(a, b, short = true))
    }

    @Test fun ordinarySpanHasNoNote() {
        assertNull(clockChange(at("2026-12-18T22:30:00Z"), at("2026-12-19T00:45:00Z")))
        assertEquals("2h 15m", span(at("2026-12-18T22:30:00Z"), at("2026-12-19T00:45:00Z")))
    }

    @Test fun swipeOntoASkippedTimeMovesForwardAndSaysSo() {
        val sat0137 = at("2026-03-28T01:37:00Z") // Sat 01:37 GMT
        val j = sameClock(sat0137, 1)
        assertTrue(j.skipped); assertFalse(j.repeated)
        assertEquals("02:37", clock(j.at))
        assertEquals("Sun 29 Mar · 01:37 is skipped → 02:37", j.label())
        // Backwards from Mon 01:30 BST lands on the same skipped Sunday time.
        assertEquals("Sun 29 Mar · 01:30 is skipped → 02:30", sameClock(at("2026-03-30T00:30:00Z"), -1).label())
    }

    @Test fun swipeOntoARepeatedTimeTakesTheFirstPass() {
        val j = sameClock(at("2026-10-24T00:30:00Z"), 1) // Sat 01:30 BST → Sun 01:30, which happens twice
        assertTrue(j.repeated)
        assertEquals(at("2026-10-25T00:30:00Z"), j.at)
        assertEquals("Sun 25 Oct · 01:30, first of two", j.label())
    }

    @Test fun ordinarySwipeIsPlain() {
        val j = sameClock(at("2026-12-18T21:43:00Z"), 1)
        assertFalse(j.skipped || j.repeated)
        assertEquals("Sat 19 Dec · 21:43", j.label())
    }
}
