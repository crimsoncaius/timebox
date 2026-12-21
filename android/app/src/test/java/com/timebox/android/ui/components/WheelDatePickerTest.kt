package com.timebox.android.ui.components

import org.junit.Assert.assertEquals
import org.junit.Test
import java.time.LocalDate
import java.util.Locale

class WheelDatePickerTest {
    @Test fun `year range defaults to 1900 through 2100 and expands for outliers`() {
        val today = LocalDate.of(2026, 12, 21)
        assertEquals(1900..2100, wheelYearRange(today, today))
        assertEquals(1850..2100, wheelYearRange(LocalDate.of(1850, 1, 1), today))
        assertEquals(1900..2200, wheelYearRange(today, today, LocalDate.of(2200, 6, 1)))
    }

    @Test fun `unbounded presets offer today tomorrow and next Monday`() {
        val monday = LocalDate.of(2026, 12, 21)
        assertEquals(
            listOf(
                DatePick("Today", LocalDate.of(2026, 12, 21)),
                DatePick("Tomorrow", LocalDate.of(2026, 12, 22)),
                DatePick("Next Mon", LocalDate.of(2026, 12, 28)),
            ),
            wheelDatePresets(monday),
        )
        val sunday = LocalDate.of(2026, 12, 20)
        assertEquals(LocalDate.of(2026, 12, 21), wheelDatePresets(sunday).last().date)
    }

    @Test fun `bounded presets step from minimum date and clamp month lengths`() {
        val start = LocalDate.of(2026, 1, 31)
        assertEquals(
            listOf(
                DatePick("Same as start", LocalDate.of(2026, 1, 31)),
                DatePick("+1 week", LocalDate.of(2026, 2, 7)),
                DatePick("+1 month", LocalDate.of(2026, 2, 28)),
                DatePick("+3 months", LocalDate.of(2026, 4, 30)),
            ),
            wheelDatePresets(LocalDate.of(2026, 1, 10), start),
        )
    }

    @Test fun `relative labels scale from days to weeks months and years`() {
        val today = LocalDate.of(2026, 12, 21)
        assertEquals("today", wheelRelativeDateLabel(today, today))
        assertEquals("tomorrow", wheelRelativeDateLabel(today.plusDays(1), today))
        assertEquals("yesterday", wheelRelativeDateLabel(today.minusDays(1), today))
        assertEquals("in 5 days", wheelRelativeDateLabel(today.plusDays(5), today))
        assertEquals("7 days ago", wheelRelativeDateLabel(today.minusDays(7), today))
        assertEquals("in 3 weeks", wheelRelativeDateLabel(today.plusDays(21), today))
        assertEquals("in 3 months", wheelRelativeDateLabel(LocalDate.of(2027, 3, 31), today))
        assertEquals("in 2 years", wheelRelativeDateLabel(LocalDate.of(2028, 12, 21), today))
    }

    @Test fun `invalid labels include year only when it differs from the selection`() {
        val min = LocalDate.of(2027, 1, 4)
        assertEquals("Before 4 Jan 2027", wheelInvalidButtonLabel(LocalDate.of(2026, 12, 28), min, Locale.UK))
        assertEquals("Before 4 Jan", wheelInvalidButtonLabel(LocalDate.of(2027, 1, 2), min, Locale.UK))
        assertEquals("Choose Mon 4 Jan 2027 or later.", wheelInvalidErrorLabel(min, Locale.UK))
    }

    @Test fun `month and year changes clamp day to the target month length`() {
        assertEquals(LocalDate.of(2026, 2, 28), wheelWithMonth(LocalDate.of(2026, 1, 31), 2))
        assertEquals(LocalDate.of(2028, 2, 29), wheelWithMonth(LocalDate.of(2028, 1, 31), 2))
        assertEquals(LocalDate.of(2026, 2, 28), wheelWithYear(LocalDate.of(2028, 2, 29), 2026))
        assertEquals(LocalDate.of(2026, 2, 28), wheelWithDay(LocalDate.of(2026, 2, 10), 31))
    }
}
