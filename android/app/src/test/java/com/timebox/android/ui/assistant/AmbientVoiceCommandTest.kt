package com.timebox.android.ui.assistant

import com.timebox.android.VoiceResult
import com.timebox.android.transcriptionFailed
import com.timebox.android.settingsChanged
import org.junit.Assert.*
import org.junit.Test

class AmbientVoiceCommandTest {
    private val sent = mutableListOf<String>()
    private val command = AmbientVoiceCommand { sent += it }
    private val result = VoiceResult("Open Habits")

    @Test fun naturalEndOfSpeechWaitsForConfirmation() {
        assertNull(command.complete(result))
        assertEquals(result.text, command.transcript)
        assertTrue(sent.isEmpty())
        command.confirm()
        command.confirm()
        assertEquals(listOf(result.text), sent)
    }

    @Test fun confirmDuringRecordingWaitsForOneFinalTranscript() {
        command.confirm()
        assertTrue(command.confirmed)
        assertTrue(sent.isEmpty())
        command.complete(result)
        command.complete(VoiceResult("Open Settings"))
        assertEquals(listOf(result.text), sent)
    }

    @Test fun cancelDiscardsStagedTextAndIgnoresLateResults() {
        command.complete(result)
        command.cancel()
        command.confirm()
        assertNull(command.transcript)
        val finishing = AmbientVoiceCommand { sent += it }
        finishing.confirm()
        finishing.cancel()
        finishing.complete(result)
        assertTrue(sent.isEmpty())
    }

    @Test fun confirmationCannotOverrideRecognitionErrorsOrConflicts() {
        for (invalid in listOf(transcriptionFailed, settingsChanged, VoiceResult(" "),
            VoiceResult("Stop tracking", conflict = "Did you mean start or stop?"))) {
            val capture = AmbientVoiceCommand { sent += it }
            capture.confirm()
            assertNotNull(capture.complete(invalid))
            capture.complete(result)
            assertNull(capture.transcript)
        }
        assertTrue(sent.isEmpty())
    }
}
