package com.timebox.android.ui.assistant

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.Stop
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.foundation.layout.size
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.timebox.android.ui.theme.TimeboxTheme

/** Like Quick Tracking, consumes only a final free-form recognition result. */
internal class AssistantSpeech(private val context: Context) {
    var listening by mutableStateOf(false)
        private set
    var finishing by mutableStateOf(false)
        private set
    var status by mutableStateOf<String?>(null)
        private set

    private var recognizer: SpeechRecognizer? = null
    private val handler = Handler(Looper.getMainLooper())
    private val timeout = Runnable { fail("Voice input did not finish. Try again.") }

    fun listen(onText: (String) -> Unit) {
        if (listening || finishing) return
        if (!SpeechRecognizer.isRecognitionAvailable(context)) {
            fail("Voice input is unavailable.")
            return
        }
        try {
            val active = SpeechRecognizer.createSpeechRecognizer(context)
            recognizer = active
            listening = true
            status = "Listening…"
            active.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {}
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onPartialResults(partialResults: Bundle?) {}
                override fun onEvent(eventType: Int, params: Bundle?) {}
                override fun onEndOfSpeech() {
                    if (recognizer === active) awaitResult()
                }
                override fun onError(error: Int) {
                    if (recognizer !== active) return
                    fail(when (error) {
                        SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "No speech heard. Try again."
                        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Allow microphone access to use voice input."
                        else -> "Voice input could not finish. Try again."
                    })
                }
                override fun onResults(results: Bundle?) {
                    if (recognizer !== active) return
                    val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim()
                    cancel()
                    if (text.isNullOrBlank()) fail("No speech heard. Try again.") else onText(text)
                }
            })
            active.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
            })
        } catch (_: RuntimeException) {
            fail("Could not start voice input. Try again.")
        }
    }

    fun stop() {
        if (!listening) return
        awaitResult()
        try {
            recognizer?.stopListening()
        } catch (_: RuntimeException) {
            fail("Voice input could not finish. Try again.")
        }
    }

    private fun awaitResult() {
        if (finishing) return
        listening = false
        finishing = true
        status = "Finishing transcription…"
        handler.postDelayed(timeout, 15_000)
    }

    fun cancel() {
        val active = recognizer
        recognizer = null
        handler.removeCallbacks(timeout)
        active?.destroy()
        listening = false
        finishing = false
        status = null
    }

    fun fail(message: String) {
        cancel()
        status = message
    }
}

@Composable
internal fun rememberAssistantSpeech(busy: Boolean): AssistantSpeech {
    val context = LocalContext.current.applicationContext
    val owner = LocalLifecycleOwner.current
    val speech = remember(context) { AssistantSpeech(context) }
    DisposableEffect(speech, owner) {
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_STOP) speech.cancel() }
        owner.lifecycle.addObserver(observer)
        onDispose {
            owner.lifecycle.removeObserver(observer)
            speech.cancel()
        }
    }
    LaunchedEffect(busy) { if (busy) speech.cancel() }
    return speech
}

@Composable
internal fun AssistantMic(speech: AssistantSpeech, enabled: Boolean, onText: (String) -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val currentEnabled by rememberUpdatedState(enabled)
    val currentOnText by rememberUpdatedState(onText)
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (currentEnabled && owner.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
            if (granted) speech.listen { currentOnText(it) }
            else speech.fail("Allow microphone access to use voice input.")
        }
    }
    IconButton(
        onClick = {
            when {
                speech.listening -> speech.stop()
                ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED ->
                    speech.listen { currentOnText(it) }
                else -> permission.launch(Manifest.permission.RECORD_AUDIO)
            }
        },
        enabled = enabled && !speech.finishing,
        modifier = Modifier.size(48.dp),
    ) {
        Icon(if (speech.listening) Icons.Outlined.Stop else Icons.Outlined.Mic,
            contentDescription = if (speech.listening) "Finish voice input" else "Dictate message",
            tint = if (enabled && !speech.finishing) TimeboxTheme.colors.onVariant else TimeboxTheme.colors.disabledContent,
            modifier = Modifier.size(20.dp))
    }
}

internal fun appendAssistantDictation(draft: String, transcript: String): String =
    listOf(draft.trimEnd(), transcript.trim()).filter { it.isNotEmpty() }.joinToString(" ").take(4000)
