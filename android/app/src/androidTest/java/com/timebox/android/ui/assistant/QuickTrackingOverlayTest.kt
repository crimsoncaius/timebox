package com.timebox.android.ui.assistant

import android.content.ActivityNotFoundException
import androidx.activity.ComponentActivity
import com.timebox.android.SystemSetting
import com.timebox.android.openSystemSetting
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import com.timebox.android.data.remote.TaskTypeDto
import com.timebox.android.quicktracking.QuickTypeOffer
import com.timebox.android.quicktracking.QuickTypePicker
import com.timebox.android.quicktracking.QuickCaptureState
import com.timebox.android.quicktracking.QuickTrackingOverlay
import com.timebox.android.quicktracking.QuickTrackingSignedOutFeedback
import com.timebox.android.quicktracking.VoiceAssistantRequest
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class QuickTrackingOverlayTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()

    @Test fun savedRecordingCanChangeOrAddATypeWithoutStartingAnotherCapture() {
        val work = TaskTypeDto(1, "Work")
        val meals = TaskTypeDto(2, "Meals")
        val neutral = TaskTypeDto(3, "unspecified")
        val current = mutableStateOf(work)
        val picking = mutableStateOf(false)
        compose.setContent { TimeboxTheme {
            val offer = QuickTypeOffer("request", current.value, listOf(work, meals, neutral))
            QuickTrackingOverlay(QuickCaptureState(saved = true, recorded = true, undoId = "request",
                message = "Tracking · Work", typeOffer = offer), false, null, false,
                onClose = {}, onRetry = {}, onSettings = {}, onChangeType = { picking.value = true })
            if (picking.value) QuickTypePicker(offer, false, null, { picking.value = false }) {
                current.value = it
                picking.value = false
            }
        } }
        compose.onNodeWithText("Undo").assertIsDisplayed()
        compose.onNodeWithText("Change type").performClick()
        compose.onNodeWithText("No Task Type").performClick()
        compose.onNodeWithText("Add type").performClick()
        compose.onNodeWithText("Search Task Types").performTextInput("Meal")
        compose.onNodeWithText("Meals").performClick()
        compose.runOnIdle { assertEquals(meals, current.value) }
    }

    @Test fun listeningAndLiveStepsKeepTheHeaderAndFooterInPlace() {
        val capture = mutableStateOf(QuickCaptureState())
        val finishing = mutableStateOf(false)
        var cancelled = false
        var typed = false
        compose.setContent { TimeboxTheme {
            QuickTrackingOverlay(capture.value, !capture.value.busy,
                if (finishing.value) "Finishing transcription…" else "Listening…", false,
                onClose = { cancelled = true }, onRetry = {}, onSettings = {}, onType = { typed = true },
                level = .8f, finishing = finishing.value)
        } }
        compose.onNodeWithText("Listening…").assertIsDisplayed()
        val header = compose.onNodeWithText("Assistant").getUnclippedBoundsInRoot()
        val cancel = compose.onNodeWithText("Cancel")
        val footer = cancel.getUnclippedBoundsInRoot()
        cancel.performClick()
        compose.onNodeWithText("Type activity").performClick()
        compose.runOnIdle {
            assertEquals(true, cancelled)
            assertEquals(true, typed)
            finishing.value = true
        }
        compose.onNodeWithText("Finishing transcription…").assertIsDisplayed()
        compose.onNodeWithText("Listening…").assertDoesNotExist()
        compose.runOnIdle {
            capture.value = QuickCaptureState(busy = true, canStop = true, steps = listOf(
                AssistantStep("context", "Checked current activity", true),
                AssistantStep("interpret", "Interpreting request…"),
            ))
        }
        compose.onNodeWithText("Interpreting request…").assertIsDisplayed()
        assertEquals(header, compose.onNodeWithText("Assistant").getUnclippedBoundsInRoot())
        assertEquals(footer.top, compose.onNodeWithText("Stop").getUnclippedBoundsInRoot().top)
    }

    @Test fun missingSettingsKeepsTypingAndRetryAvailable() {
        val status = mutableStateOf("Microphone permission is off.")
        val activity = compose.activity
        var typed = false
        compose.setContent {
            TimeboxTheme {
                QuickTrackingOverlay(QuickCaptureState(), false, status.value, true,
                    onClose = {}, onRetry = {}, onType = { typed = true },
                    onSettings = {
                        val setting = SystemSetting.AppDetails
                        if (!activity.openSystemSetting(setting) { throw ActivityNotFoundException() }) {
                            status.value = setting.unavailable
                        }
                    })
            }
        }
        compose.onNodeWithText("Settings").performClick()
        compose.onNodeWithText(SystemSetting.AppDetails.unavailable).assertIsDisplayed()
        compose.onNodeWithText("Retry").assertIsDisplayed()
        compose.onNodeWithText("Type activity").performClick()
        compose.runOnIdle { assertEquals(true, typed) }
    }

    @Test fun captureNeverShowsTranscriptionAndFailureOffersRecovery() {
        val capture = mutableStateOf(QuickCaptureState(text = "private spoken activity", busy = true))
        var retries = 0
        var settings = 0
        var closes = 0
        var speaks = 0
        val hasSettings = mutableStateOf(true)
        compose.setContent {
            TimeboxTheme {
                QuickTrackingOverlay(capture.value, false, null, hasSettings.value,
                    { closes++ }, { retries++ }, { settings++ }, { speaks++ })
            }
        }
        compose.onNodeWithContentDescription("Checking request").assertIsDisplayed()
        compose.onNodeWithText("private spoken activity").assertDoesNotExist()
        compose.onAllNodes(hasSetTextAction()).assertCountEquals(0)
        compose.onNodeWithText("Retry").assertDoesNotExist()
        compose.runOnIdle { capture.value = QuickCaptureState(message = "Microphone unavailable", failureId = "voice") }
        compose.onNodeWithText("Microphone unavailable").assertIsDisplayed()
        compose.onNodeWithText("Retry").performClick()
        compose.onNodeWithText("Settings").performClick()
        compose.runOnIdle {
            hasSettings.value = false
            capture.value = QuickCaptureState(text = "private spoken activity", message = "Could not save",
                failureId = "submission")
        }
        compose.onNodeWithText("private spoken activity").assertDoesNotExist()
        compose.onNodeWithText("Speak again").performClick()
        compose.onNodeWithContentDescription("Close voice tracking").performClick()
        compose.runOnIdle {
            assertEquals(1, retries); assertEquals(1, settings); assertEquals(1, closes)
            assertEquals(1, speaks)
            capture.value = QuickCaptureState(saved = true)
        }
        compose.onNodeWithContentDescription("Activity recorded").assertIsDisplayed()
        compose.onNodeWithText("Microphone unavailable").assertDoesNotExist()
        compose.onNodeWithText("private spoken activity").assertDoesNotExist()
    }

    @Test fun progressIsVisibleWithoutThePrivateCommand() {
        var stopped = false
        val capture = QuickCaptureState(text = "private command", busy = true, canStop = true, steps = listOf(
            AssistantStep("context", "Checked current activity", true),
            AssistantStep("interpret", "Interpreting request…"),
        ))
        compose.setContent { TimeboxTheme {
            QuickTrackingOverlay(capture, false, null, false, {}, {}, {}, onStop = { stopped = true })
        } }
        compose.onNodeWithText("private command").assertDoesNotExist()
        compose.onNodeWithText("Checked current activity").assertIsDisplayed()
        compose.onNodeWithText("Interpreting request…").assertIsDisplayed()
        compose.onNodeWithText("Stop").performClick()
        compose.runOnIdle { assertEquals(true, stopped) }
    }

    @Test fun assistantHandoffOffersToOpenConversationWithoutShowingTheUtterance() {
        var opens = 0
        val request = VoiceAssistantRequest("private question", "test")
        compose.setContent {
            TimeboxTheme {
                QuickTrackingOverlay(QuickCaptureState(text = request.text, assistantRequest = request), false,
                    null, false, {}, {}, {}, typing = true, onAssistant = { opens++ })
            }
        }
        compose.onNodeWithText(request.text).assertDoesNotExist()
        compose.onNodeWithText("Record").assertDoesNotExist()
        compose.onNodeWithText("Open Assistant").performClick()
        compose.runOnIdle { assertEquals(1, opens) }
    }

    @Test fun signedOutFeedbackOffersOpenTimeboxDismissAndRespectsTimeout() {
        var opens = 0
        var dismisses = 0
        val resumed = mutableStateOf(true)
        var clock = 0L
        compose.setContent {
            TimeboxTheme(darkTheme = true) {
                QuickTrackingSignedOutFeedback(
                    resumed = resumed.value,
                    onOpenTimebox = { opens++ },
                    onDismiss = { dismisses++ },
                    timeoutMillis = 6_000L,
                    uptimeMillis = { clock },
                )
            }
        }
        compose.onNodeWithText("Sign in to track activity.").assertIsDisplayed()
        compose.onNodeWithText("Open Timebox").performClick()
        compose.onNodeWithContentDescription("Dismiss").performClick()
        compose.runOnIdle {
            assertEquals(1, opens)
            assertEquals(1, dismisses)
        }
    }
}
