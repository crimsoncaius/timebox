package com.timebox.android.ui.components

import org.junit.Assert.assertEquals
import org.junit.Test
import java.time.LocalTime

class TimeboxTimePickerTest {
    @Test fun `opens at the preferred step unless the value is off its grid`() {
        assertEquals(5, initialTimeStep(LocalTime.of(10, 30), 5))
        assertEquals(1, initialTimeStep(LocalTime.of(10, 7), 5))
        assertEquals(15, initialTimeStep(LocalTime.of(9, 45), 15))
        assertEquals(1, initialTimeStep(LocalTime.of(9, 50), 15))
        assertEquals(1, initialTimeStep(LocalTime.of(9, 0), 1))
    }

    @Test fun `minute wheel lists one hour at the chosen step`() {
        assertEquals(60, minuteOptions(1).size)
        assertEquals(listOf(0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55), minuteOptions(5))
        assertEquals(listOf(0, 15, 30, 45), minuteOptions(15))
    }

    @Test fun `changing step snaps within the hour`() {
        assertEquals(LocalTime.of(10, 5), snapToStep(LocalTime.of(10, 7), 5))
        assertEquals(LocalTime.of(10, 15), snapToStep(LocalTime.of(10, 8), 15))
        // Never rolls into the next hour.
        assertEquals(LocalTime.of(10, 55), snapToStep(LocalTime.of(10, 58), 5))
        assertEquals(LocalTime.of(10, 45), snapToStep(LocalTime.of(10, 59), 15))
    }

    @Test fun `labels are always 24-hour`() {
        assertEquals("00:05", pickerLabel(LocalTime.of(0, 5)))
        assertEquals("17:45", pickerLabel(LocalTime.of(17, 45)))
    }

    @Test fun `chip durations are compact`() {
        listOf(0L to "0m", 5L to "5m", 30L to "30m", 60L to "1h", 90L to "1h 30m", 120L to "2h")
            .forEach { (minutes, expected) -> assertEquals(expected, shortDuration(minutes)) }
    }
}
