package com.timebox.android.ui.day

import org.junit.Assert.assertEquals
import org.junit.Test
import java.time.LocalTime

class PlannedEndChipsTest {
    @Test fun `offers common lengths after the start`() {
        val chips = plannedEndChips(9 * 60)
        assertEquals(listOf("30m", "45m", "1h", "1h 30m", "2h"), chips.map { it.label })
        assertEquals(listOf(LocalTime.of(9, 30), LocalTime.of(9, 45), LocalTime.of(10, 0), LocalTime.of(10, 30), LocalTime.of(11, 0)), chips.map { it.time })
    }

    @Test fun `stops at the end of the day, which is chosen as midnight`() {
        val chips = plannedEndChips(23 * 60)
        assertEquals(listOf("30m", "45m", "1h"), chips.map { it.label })
        assertEquals(LocalTime.MIDNIGHT, chips.last().time)
    }
}
