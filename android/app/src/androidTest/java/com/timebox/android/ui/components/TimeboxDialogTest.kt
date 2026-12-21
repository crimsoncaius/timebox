package com.timebox.android.ui.components

import androidx.compose.material3.Text
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class TimeboxDialogTest {
    @get:Rule val compose = createComposeRule()

    @Test fun showsNeutralKickerNoteAndContentAndRoutesEachButton() {
        var dismissed = 0
        var cancelled = 0
        var confirmed = 0
        compose.setContent {
            TimeboxTheme(darkTheme = true) {
                TimeboxDialog(
                    title = "Delete this goal?",
                    body = "This cannot be undone.",
                    onDismiss = { dismissed++ },
                    kicker = "Time goal",
                    tone = DialogTone.Destructive,
                    dismissLabel = "Type instead",
                    onCancel = { cancelled++ },
                    note = "Actual Blocks stay unchanged.",
                    primary = SheetPrimary.Action("Delete goal") { confirmed++ },
                ) { Text("Extra detail") }
            }
        }
        compose.onNodeWithText("TIME GOAL").assertIsDisplayed()
        compose.onNodeWithText("Actual Blocks stay unchanged.").assertIsDisplayed()
        compose.onNodeWithText("Extra detail").assertIsDisplayed()
        compose.onNodeWithText("Type instead").performClick()
        compose.onNodeWithText("Delete goal").performClick()
        compose.runOnIdle {
            assertEquals(0, dismissed)
            assertEquals(1, cancelled)
            assertEquals(1, confirmed)
        }
    }

    @Test fun busyLocksBothActionsAndDisabledPrimaryNamesWhy() {
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                TimeboxDialog(
                    title = "Delete this goal?",
                    body = null,
                    onDismiss = {},
                    tone = DialogTone.Destructive,
                    busy = true,
                    primary = SheetPrimary.Disabled("Deleting…"),
                )
            }
        }
        compose.onNodeWithText("Cancel").assertIsNotEnabled()
        compose.onNodeWithText("Deleting…").assertIsNotEnabled()
    }
}
