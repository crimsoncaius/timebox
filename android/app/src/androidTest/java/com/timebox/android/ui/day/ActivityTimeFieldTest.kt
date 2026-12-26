package com.timebox.android.ui.day

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.Instant
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class ActivityTimeFieldTest {
    @get:Rule val compose = createComposeRule()
    private var value by mutableStateOf(ActivityTimeValue("2026-10-03T08:00"))
    private var now = Instant.parse("2026-10-03T00:13:40Z")

    private fun open(zone: String) {
        compose.setContent { TimeboxTheme {
            ActivityTimeField("End", value, ZoneId.of(zone), compact = true, actual = true, clock = { now }) { value = it }
        } }
        compose.onNodeWithContentDescription("End time").performClick()
    }

    @Test fun nowUsesTheMinuteOfTheTap() {
        open("Asia/Singapore")
        compose.runOnIdle { now = Instant.parse("2026-10-03T00:14:05Z") }
        compose.onNodeWithText("Now").performClick().assertIsSelected()
        compose.onNodeWithText("Set 08:14").performClick()
        compose.runOnIdle { assertEquals("2026-10-03T08:14", value.local) }
    }

    @Test fun nowAfterMidnightMovesToTheNewDate() {
        value = ActivityTimeValue("2026-10-02T23:50")
        now = Instant.parse("2026-10-02T15:59:30Z")
        open("Asia/Singapore")
        compose.runOnIdle { now = Instant.parse("2026-10-02T16:01:00Z") }
        compose.onNodeWithText("Now").performClick()
        compose.onNodeWithText("Set 00:01").performClick()
        compose.runOnIdle { assertEquals("2026-10-03T00:01", value.local) }
    }

    @Test fun skippedTimeCannotBeSet() {
        value = ActivityTimeValue("2026-03-08T03:21")
        open("America/New_York")
        compose.onNodeWithTag("timePicker.hour").performSemanticsAction(SemanticsActions.SetProgress) { it(2f) }
        compose.onNodeWithTag("timePicker.value").assertTextEquals("02:21")
        compose.onNodeWithText("That time doesn’t exist on this date").assertIsDisplayed()
        compose.onNodeWithText("Set 02:21").assertDoesNotExist()
        compose.runOnIdle { assertEquals("2026-03-08T03:21", value.local) }
    }
}
