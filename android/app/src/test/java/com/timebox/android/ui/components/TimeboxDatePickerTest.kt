package com.timebox.android.ui.components

import java.time.DayOfWeek
import java.time.LocalDate
import java.time.YearMonth
import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TimeboxDatePickerTest {
    @Test fun weeksStartOnMondayWhateverTheLocale() {
        val saved = Locale.getDefault()
        try {
            for (locale in listOf(Locale.US, Locale.UK, Locale.forLanguageTag("ar-SA"))) {
                Locale.setDefault(locale)
                val weeks = mondayFirstWeeks(YearMonth.of(2026, 12))
                // 1 December 2026 is a Tuesday, so Monday's cell is empty.
                assertNull(weeks.first()[0])
                assertEquals(LocalDate.of(2026, 12, 1), weeks.first()[1])
                weeks.flatten().filterNotNull().forEachIndexed { _, date ->
                    val column = weeks.first { date in it }.indexOf(date)
                    assertEquals(date.dayOfWeek, DayOfWeek.of(column + 1))
                }
                // Sunday 20 December closes its week.
                assertEquals(LocalDate.of(2026, 12, 20), weeks[2][6])
            }
        } finally {
            Locale.setDefault(saved)
        }
    }

    @Test fun monthsUseOnlyTheWeeksTheyTouch() {
        // February 2027 starts on a Monday and fills exactly four weeks.
        assertEquals(4, mondayFirstWeeks(YearMonth.of(2027, 2)).size)
        // May 2027 starts on a Saturday and needs six rows.
        val may = mondayFirstWeeks(YearMonth.of(2027, 5))
        assertEquals(6, may.size)
        assertTrue(may.all { it.size == 7 })
        assertEquals(31, may.flatten().filterNotNull().size)
    }

    @Test fun boundsDisableDaysAndMonthsAndClampTheStart() {
        val today = LocalDate.of(2026, 12, 20)
        assertTrue(dateAllowed(today, null, today))
        assertFalse(dateAllowed(today.plusDays(1), null, today))
        assertFalse(dateAllowed(today.minusDays(1), today, null))
        assertEquals(today, clampDate(today.plusDays(5), null, today))
        assertEquals(today, clampDate(today.minusDays(5), today, null))
        assertTrue(monthAllowed(YearMonth.of(2026, 12), null, today))
        assertFalse(monthAllowed(YearMonth.of(2027, 1), null, today))
        assertFalse(monthAllowed(YearMonth.of(2026, 11), today, null))
    }

    @Test fun picksAndRelativeLabels() {
        val sunday = LocalDate.of(2026, 12, 20)
        assertEquals(LocalDate.of(2026, 12, 21), upcomingDatePicks(sunday).last().date)
        assertEquals(LocalDate.of(2026, 12, 28), upcomingDatePicks(sunday.plusDays(1)).last().date)
        assertEquals("Today", relativeDayLabel(sunday, sunday))
        assertEquals("Tomorrow", relativeDayLabel(sunday.plusDays(1), sunday))
        assertEquals("In 3 days", relativeDayLabel(sunday.plusDays(3), sunday))
        assertEquals("2 days ago", relativeDayLabel(sunday.minusDays(2), sunday))
    }
}
