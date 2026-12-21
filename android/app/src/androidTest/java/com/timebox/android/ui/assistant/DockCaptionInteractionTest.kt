package com.timebox.android.ui.assistant

import android.speech.RecognizerIntent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.width
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.ui.AppRoutes
import com.timebox.android.ui.components.NavigationDock
import com.timebox.android.ui.theme.TimeboxTheme
import com.timebox.android.voiceIntent
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

class DockCaptionInteractionTest {
    @get:Rule val compose = createComposeRule()

    @Test fun liveStepsDisappearOnSuccessAndRemainInspectableOnFailure() {
        val steps = listOf(AssistantStep("a", "Check schedule", true), AssistantStep("b", "Prepare plan change"))
        val caption = mutableStateOf(DockCaption("Move Gym", "Working", streaming = true, steps = steps))
        var undone = false
        compose.setContent { TimeboxTheme {
            AssistantDockCaptions(caption.value, {}, {}, onUndo = { undone = true })
        } }
        compose.onNodeWithText("Check schedule").assertIsDisplayed()
        compose.onNodeWithText("Prepare plan change").assertIsDisplayed()
        compose.runOnIdle {
            caption.value = caption.value.copy(streaming = false, saved = true, steps = steps.map { it.copy(ok = true) },
                reschedule = Reschedule("Gym", "Today at 6", "Tomorrow at 6"))
        }
        compose.onNodeWithText("Today at 6").assertIsDisplayed()
        compose.onNodeWithText("Tomorrow at 6").assertIsDisplayed()
        compose.onNodeWithText("Check schedule").assertDoesNotExist()
        compose.onNodeWithText("Show steps (2)").assertDoesNotExist()
        compose.onNodeWithText("Undo").performClick()
        compose.runOnIdle {
            assertTrue(undone)
            caption.value = DockCaption("When?", "At noon", action = "Details", steps = steps)
        }
        compose.onNodeWithText("Details").assertIsDisplayed()
        compose.onNodeWithText("Show steps (2)").assertDoesNotExist()
        compose.runOnIdle { caption.value = caption.value.copy(error = true, reply = "Interrupted") }
        compose.onNodeWithText("Show steps (2)").performClick()
        compose.onNodeWithText("Check schedule").assertIsDisplayed()
        compose.onNodeWithText("Prepare plan change — interrupted").assertIsDisplayed()
    }

    @Test fun conversationSummaryExpandsWithoutChangingTheAnswer() {
        val steps = listOf(AssistantStep("a", "Checked tasks", true, "read_tasks"))
        compose.setContent { TimeboxTheme {
            AssistantSteps(steps, running = false, summary = steps.summary())
        } }
        compose.onNodeWithContentDescription("Completed").assertDoesNotExist()
        compose.onNodeWithText("Checked tasks").performClick()
        compose.onNodeWithContentDescription("Completed").assertIsDisplayed()
    }

    @Test fun partialRecognitionIsOptIn() {
        assertFalse(voiceIntent().getBooleanExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true))
        assertTrue(voiceIntent(partialResults = true).getBooleanExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false))
    }

    @Test fun recordingKeepsMoreVisibleAndBothActionsReachable() {
        val confirmed = mutableStateOf(false)
        var cancelled = false
        compose.setContent { TimeboxTheme {
            NavigationDock(listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan, AppRoutes.Habits),
                AppRoutes.DayPattern, {}, modifier = Modifier.width(360.dp), trailingAction = {
                    RecordingPill(confirmed.value, "Listening", .5f, inHeader = false,
                        onCancel = { cancelled = true }, onSend = { confirmed.value = true })
                })
        } }
        val strip = compose.onNodeWithTag("shortcut-strip").getUnclippedBoundsInRoot()
        val fourth = compose.onNodeWithContentDescription("More").getUnclippedBoundsInRoot()
        assertTrue(fourth.right <= strip.right)
        val cancel = compose.onNodeWithContentDescription("Cancel recording")
        val send = compose.onNodeWithContentDescription("Send recording")
        cancel.assertWidthIsEqualTo(48.dp)
        send.assertWidthIsEqualTo(48.dp).performClick()
        send.assertDoesNotExist()
        cancel.performClick()
        compose.runOnIdle { assertTrue(cancelled) }
    }

    @Test fun shortcutsStayUsableWhileSpeakingAndReading() {
        val route = mutableStateOf(AppRoutes.DayPattern)
        val caption = mutableStateOf<DockCaption?>(DockCaption("When am I", "Listening…", capturing = true))
        var opened = false
        compose.setContent {
            TimeboxTheme {
                Column {
                    caption.value?.let { AssistantDockCaptions(it, onOpen = { opened = true }, onDismiss = { caption.value = null }) }
                    NavigationDock(listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan), route.value, { route.value = it })
                }
            }
        }
        compose.onNodeWithText("When am I").assertIsDisplayed()
        compose.onNodeWithContentDescription("Cancel voice input").assertIsDisplayed()
        compose.onNodeWithContentDescription("Tasks").performClick()
        compose.runOnIdle {
            assertEquals(AppRoutes.BattlePlan, route.value)
            caption.value = AssistantExchange("When am I free?", "4–5 PM is free.", "Complete").dockCaption()
        }
        compose.onNodeWithText("When am I free?").assertIsDisplayed()
        compose.onNodeWithText("4–5 PM is free.").assertIsDisplayed()
        compose.onNodeWithContentDescription("Day").performClick()
        compose.onNodeWithText("Open").performClick()
        compose.runOnIdle {
            assertEquals(AppRoutes.DayPattern, route.value)
            assertTrue(opened)
        }
        compose.onNodeWithContentDescription("Dismiss captions").performClick()
        compose.onNodeWithText("4–5 PM is free.").assertDoesNotExist()
        compose.onNodeWithTag("shortcut-strip").assertIsDisplayed()
    }
}
