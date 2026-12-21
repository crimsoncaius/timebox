package com.timebox.android.ui.components

import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import java.util.Locale
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class TimeboxDatePickerSheetTest {
    @get:Rule val compose = createComposeRule()
    private val today = LocalDate.of(2026, 12, 20)
    private val savedLocale = Locale.getDefault()

    // A Sunday-first locale: the grid must still lead with Monday.
    @Before fun useUsLocale() = Locale.setDefault(Locale.US)
    @After fun restoreLocale() = Locale.setDefault(savedLocale)

    @Test fun quickPickAndConfirmCommitTheChosenDay() {
        var committed: LocalDate? = null
        compose.setContent {
            TimeboxTheme(darkTheme = true) {
                TimeboxDatePickerSheet("Deadline", LocalDate.of(2026, 12, 23), { committed = it }, {}, today = today)
            }
        }
        compose.onNodeWithText("MON").assertExists()
        compose.onNodeWithContentDescription("Sunday 20 December 2026, today").assertExists()
        compose.onNodeWithContentDescription("Wednesday 23 December 2026").assertIsSelected()
        compose.onNodeWithText("Next Monday").performClick()
        compose.onNodeWithText("Set 21 Dec").performClick()
        compose.runOnIdle { assertEquals(LocalDate.of(2026, 12, 21), committed) }
    }

    @Test fun cancelLeavesTheValueUnchanged() {
        var committed: LocalDate? = null
        var dismissed = false
        compose.setContent {
            TimeboxTheme {
                TimeboxDatePickerSheet("Deadline", today, { committed = it }, { dismissed = true }, today = today)
            }
        }
        compose.onNodeWithContentDescription("Thursday 24 December 2026").performClick()
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertNull(committed); assertTrue(dismissed) }
    }

    @Test fun maxDateDisablesLaterDaysAndMonths() {
        compose.setContent {
            TimeboxTheme {
                TimeboxDatePickerSheet("Started", today.plusDays(4), {}, {}, today = today, maxDate = today)
            }
        }
        // The start clamps to the latest allowed day.
        compose.onNodeWithText("Set 20 Dec").assertExists()
        compose.onNodeWithContentDescription("Monday 21 December 2026").assertIsNotEnabled()
        compose.onNodeWithContentDescription("Next month").assertIsNotEnabled()
    }

    @Test fun monthChooserJumpsAcrossYears() {
        var committed: LocalDate? = null
        compose.setContent {
            TimeboxTheme {
                TimeboxDatePickerSheet("Deadline", today, { committed = it }, {}, today = today)
            }
        }
        compose.onNodeWithText("December").performClick()
        compose.onNodeWithContentDescription("Next year").performClick()
        compose.onNodeWithContentDescription("March 2027").performClick()
        compose.onNodeWithContentDescription("Monday 1 March 2027").performClick()
        compose.onNodeWithText("Set 1 Mar").performClick()
        compose.runOnIdle { assertEquals(LocalDate.of(2027, 3, 1), committed) }
    }
}
