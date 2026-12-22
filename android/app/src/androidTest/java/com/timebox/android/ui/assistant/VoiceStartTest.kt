package com.timebox.android.ui.assistant

import android.Manifest
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class VoiceStartTest {
    @get:Rule val compose = createComposeRule()

    @Test fun grantedMicrophoneStartsOnFirstTapWithoutAnotherPrompt() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        instrumentation.uiAutomation.grantRuntimePermission(
            instrumentation.targetContext.packageName, Manifest.permission.RECORD_AUDIO
        )
        var starts = 0
        compose.setContent {
            val start = rememberVoiceStart(rememberAssistantSpeech(false), enabled = true) { starts++ }
            Button(onClick = start) { Text("Dictate") }
        }
        compose.onNodeWithText("Dictate").performClick()
        compose.runOnIdle { assertEquals(1, starts) }
    }
}
