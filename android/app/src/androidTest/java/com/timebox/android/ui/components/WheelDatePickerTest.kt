package com.timebox.android.ui.components

import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performSemanticsAction
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.time.LocalDate

class WheelDatePickerTest {
    @get:Rule val compose = createComposeRule()

    @Test fun cancelDoesNotCommitDate() {
        var committed: LocalDate? = null
        var dismissed = false
        compose.setContent {
            TimeboxTheme(darkTheme = true) {
                WheelDatePicker(
                    title = "Start date",
                    initialDate = LocalDate.of(2026, 9, 7),
                    onConfirm = { committed = it },
                    onDismiss = { dismissed = true },
                    today = LocalDate.of(2026, 9, 7),
                )
            }
        }
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertNull(committed); assertTrue(dismissed) }
    }

    @Test fun endBeforeStartShowsErrorAndPresetRecovers() {
        var committed: LocalDate? = null
        val start = LocalDate.of(2027, 1, 4)
        val before = LocalDate.of(2026, 12, 28)
        compose.setContent {
            TimeboxTheme(darkTheme = true) {
                WheelDatePicker(
                    title = "End date",
                    initialDate = before,
                    onConfirm = { committed = it },
                    onDismiss = {},
                    minimumDate = start,
                    today = LocalDate.of(2026, 12, 21),
                )
            }
        }
        compose.onNodeWithTag("wheelDatePicker.error").assertIsDisplayed()
        compose.onNodeWithText(wheelInvalidButtonLabel(before, start)).assertIsNotEnabled()
        compose.onNodeWithText("Same as start").performClick()
        compose.onNodeWithTag("wheelDatePicker.error").assertDoesNotExist()
        compose.onNodeWithText("Set ${wheelActionDateLabel(start)}").assertIsEnabled().performClick()
        compose.runOnIdle { assertEquals(start, committed) }
    }

    @Test fun sameDayEndIsAllowedAndPreservesLeapDate() {
        val date = LocalDate.of(2028, 2, 29)
        var committed: LocalDate? = null
        compose.setContent {
            TimeboxTheme {
                WheelDatePicker(
                    title = "End date",
                    initialDate = date,
                    onConfirm = { committed = it },
                    onDismiss = {},
                    minimumDate = date,
                    today = LocalDate.of(2028, 2, 1),
                )
            }
        }
        compose.onNodeWithText("Set ${wheelActionDateLabel(date)}").performClick()
        compose.runOnIdle { assertEquals(date, committed) }
    }

    @Test fun presetChipSelectsDateAndSetNamesIt() {
        var committed: LocalDate? = null
        val today = LocalDate.of(2026, 12, 21)
        val tomorrow = today.plusDays(1)
        compose.setContent {
            TimeboxTheme {
                WheelDatePicker(
                    title = "Goal start date",
                    initialDate = today,
                    onConfirm = { committed = it },
                    onDismiss = {},
                    today = today,
                )
            }
        }
        compose.onNodeWithText("Tomorrow").performClick()
        compose.onNodeWithText("Set ${wheelActionDateLabel(tomorrow)}").performClick()
        compose.runOnIdle { assertEquals(tomorrow, committed) }
    }

    @Test fun wheelsAreAdjustableAndClampShortMonths() {
        var committed: LocalDate? = null
        compose.setContent {
            TimeboxTheme {
                WheelDatePicker(
                    title = "Start date",
                    initialDate = LocalDate.of(2026, 1, 31),
                    onConfirm = { committed = it },
                    onDismiss = {},
                    today = LocalDate.of(2026, 1, 15),
                )
            }
        }
        compose.onNodeWithTag("wheelDatePicker.day")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "31"))
        compose.onNodeWithTag("wheelDatePicker.month")
            .performSemanticsAction(SemanticsActions.SetProgress) { it(1f) }
        val feb28 = LocalDate.of(2026, 2, 28)
        compose.onNodeWithTag("wheelDatePicker.day")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "28"))
        compose.onNodeWithText("Set ${wheelActionDateLabel(feb28)}").performClick()
        compose.runOnIdle { assertEquals(feb28, committed) }
    }
}
