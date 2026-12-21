package com.timebox.android.ui.components

import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.data.Lane
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.time.LocalTime

class TimeboxTimePickerTest {
    @get:Rule val compose = createComposeRule()

    private var confirmed: LocalTime? = null
    private var dismissed = false

    private fun show(initial: LocalTime, chips: List<TimeChip> = emptyList(), preferredStep: Int = 5) {
        compose.setContent { TimeboxTheme {
            TimeboxTimePicker(
                kicker = "Planned · End", initial = initial, lane = Lane.Planned, chips = chips,
                preferredStep = preferredStep, onConfirm = { confirmed = it }, onDismiss = { dismissed = true },
            )
        } }
    }

    @Test fun presetSetsTheTimeAndSetNamesIt() {
        show(LocalTime.of(10, 30), listOf(TimeChip("1h", LocalTime.of(10, 0)), TimeChip("2h", LocalTime.of(11, 0))))
        compose.onNodeWithText("Set 10:30").assertIsDisplayed()
        compose.onNodeWithText("2h").performClick()
        compose.onNodeWithTag("timePicker.value").assertTextEquals("11:00")
        compose.onNodeWithText("Set 11:00").performClick()
        compose.runOnIdle { assertEquals(LocalTime.of(11, 0), confirmed) }
    }

    @Test fun cancelLeavesTheCallerUnchanged() {
        show(LocalTime.of(9, 0))
        compose.onNodeWithText("2h", useUnmergedTree = true).assertDoesNotExist()
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertTrue(dismissed); assertNull(confirmed) }
    }

    @Test fun offGridValueOpensAtOneMinuteAndCoarserStepSnaps() {
        show(LocalTime.of(10, 7))
        compose.onNodeWithText("1 min").assertIsSelected()
        compose.onNodeWithText("15 min").performClick()
        compose.onNodeWithTag("timePicker.value").assertTextEquals("10:00")
    }

    @Test fun wheelsAreAdjustableForTalkBack() {
        show(LocalTime.of(10, 30))
        compose.onNodeWithTag("timePicker.hour")
            .assert(SemanticsMatcher.expectValue(androidx.compose.ui.semantics.SemanticsProperties.StateDescription, "10"))
            .performSemanticsAction(SemanticsActions.SetProgress) { it(14f) }
        compose.onNodeWithTag("timePicker.value").assertTextEquals("14:30")
        compose.onNodeWithText("Set 14:30").performClick()
        compose.runOnIdle { assertEquals(LocalTime.of(14, 30), confirmed) }
    }
}
