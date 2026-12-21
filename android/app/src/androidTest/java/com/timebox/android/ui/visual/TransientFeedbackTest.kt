package com.timebox.android.ui.visual

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Surface
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.components.TransientFeedback
import com.timebox.android.ui.components.TransientSnackbarVisuals
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class TransientFeedbackTest {
    @get:Rule val compose = createComposeRule()

    @Test fun lightFeedbackActionsAndVisuals() = verify(false)
    @Test fun darkFeedbackActionsAndVisuals() = verify(true)

    private fun verify(dark: Boolean) {
        var actions = 0
        var dismisses = 0
        compose.setContent {
            TimeboxTheme(darkTheme = dark) {
                Surface(Modifier.fillMaxSize(), color = TimeboxTheme.colors.bg) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                        TransientFeedback("Task completed", detail = "2 future Planned Blocks removed.", actionLabel = "Undo", onAction = { actions++ }, onDismiss = { dismisses++ })
                        TransientFeedback("Could not restore Prepare the quarterly review and confirm next steps", detail = "Restore unavailable. Try again.", actionLabel = "Retry", isError = true)
                        TransientFeedback("Restoring task", actionLabel = "Restoring…", actionsEnabled = false)
                        TransientFeedback("Task created", actionLabel = "Open")
                        TransientFeedback("Plan saved")
                    }
                }
            }
        }
        compose.onNodeWithText("Restoring…").assertIsNotEnabled()
        compose.onNodeWithText("Undo").performClick()
        compose.onNodeWithContentDescription("Dismiss").performClick()
        compose.runOnIdle { assertEquals(1, actions); assertEquals(1, dismisses) }
    }

    @Test fun errorSnackbarVisualsUsesAssertiveLiveRegionAndRetries() {
        var result: SnackbarResult? = null
        compose.setContent {
            TimeboxTheme(darkTheme = true) {
                val hostState = remember { SnackbarHostState() }
                LaunchedEffect(Unit) {
                    result = hostState.showSnackbar(
                        TransientSnackbarVisuals(
                            message = "Couldn’t update shortcuts.",
                            actionLabel = "Retry",
                            withDismissAction = true,
                            duration = SnackbarDuration.Long,
                            isError = true,
                        ),
                    )
                }
                Surface(Modifier.fillMaxSize(), color = TimeboxTheme.colors.bg) {
                    SnackbarHost(hostState) { data -> TransientFeedback(data) }
                }
            }
        }
        compose.onNode(SemanticsMatcher.expectValue(SemanticsProperties.LiveRegion, LiveRegionMode.Assertive)).assertIsDisplayed()
        compose.onNodeWithText("Couldn’t update shortcuts.").assertIsDisplayed()
        compose.onNodeWithContentDescription("Dismiss").assertIsDisplayed()
        compose.onNodeWithText("Retry").performClick()
        compose.runOnIdle { assertEquals(SnackbarResult.ActionPerformed, result) }
    }
}
