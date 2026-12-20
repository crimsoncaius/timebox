package com.timebox.android.ui.assistant

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.SpeechRecognizer
import com.timebox.android.AccountPlanner
import com.timebox.android.TimeboxApplication
import com.timebox.android.needsVoiceConsent
import com.timebox.android.ui.VoiceConsentDialog
import com.timebox.android.ui.rememberPlannerPreferences
import com.timebox.android.ui.LocalAccountPlanner
import com.timebox.android.VoiceInput
import com.timebox.android.VoiceResult
import com.timebox.android.nativeVoice
import com.timebox.android.resolveVoice
import com.timebox.android.voiceIntent
import com.timebox.android.voiceTranscript
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.Stop
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.compositionLocalOf
import com.timebox.android.ui.components.dockIconSize
import com.timebox.android.ui.components.dockSlotSize
import com.timebox.android.ui.components.dockSurface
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

internal class AmbientVoiceCommand(onSend: (String) -> Unit) {
    private var send: ((String) -> Unit)? = onSend
    var confirmed by mutableStateOf(false)
        private set
    var transcript by mutableStateOf<String?>(null)
        private set

    fun confirm() {
        if (send == null) return
        confirmed = true
        sendIfReady()
    }

    fun complete(result: VoiceResult): String? {
        if (send == null || transcript != null) return null
        val error = result.prompt(command = true) ?: "No speech heard. Try again.".takeIf { result.text.isBlank() }
        if (error != null) {
            cancel()
            return error
        }
        transcript = result.text
        sendIfReady()
        return null
    }

    private fun sendIfReady() {
        val text = transcript ?: return
        val submit = send ?: return
        if (!confirmed) return
        cancel()
        submit(text)
    }

    fun cancel() {
        send = null
        transcript = null
    }
}

internal class AssistantSpeech(context: Context, planner: AccountPlanner?) {
    var listening by mutableStateOf(false)
        private set
    var finishing by mutableStateOf(false)
        private set
    var status by mutableStateOf<String?>(null)
        private set
    var notice by mutableStateOf<String?>(null)
        private set
    var command by mutableStateOf<AmbientVoiceCommand?>(null)
        private set
    var level by mutableStateOf(0f)
        private set
    private var partialTranscript by mutableStateOf("")
    val transcript get() = command?.transcript ?: partialTranscript

    private var recognizer: SpeechRecognizer? = null
    private val input = VoiceInput(context, planner) { notice = com.timebox.android.tryingLocalNotice }
    private val handler = Handler(Looper.getMainLooper())
    private val timeout = Runnable { fail("Voice input did not finish. Try again.") }

    fun listen(screen: AssistantScreenContext?, onText: (String) -> Unit) {
        if (listening || finishing || command != null) return
        notice = null
        val pending = if (screen == null) null else AmbientVoiceCommand { text ->
            val feedback = notice
            cancel()
            notice = feedback
            onText(text)
        }
        command = pending
        fun complete(result: VoiceResult) {
            if (pending == null) {
                cancel()
                notice = result.notice
                val message = result.prompt(command = false)
                if (message != null) status = message else onText(result.text)
            } else if (command === pending) {
                releaseInput()
                status = "Ready to send"
                notice = result.notice
                pending.complete(result)?.let {
                    fail(it)
                    notice = result.notice
                }
            }
        }
        try {
            listening = true
            status = "Listening…"
            if (input.startCloud(screen, ::awaitResult, { if (pending != null) partialTranscript = it }, ::complete,
                    onLevel = if (pending == null) null else { value -> if (listening && command === pending) level = value })) return
            val active = input.nativeRecognizer() ?: return fail("Voice input is unavailable.")
            recognizer = active
            val hints = input.hints
            active.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {}
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {
                    if (recognizer === active && listening && pending != null) level = (rmsdB / 10f).coerceIn(0f, 1f)
                }
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onPartialResults(partialResults: Bundle?) {
                    if (recognizer !== active || screen == null) return
                    partialResults.voiceTranscript(hints)?.let { partialTranscript = it }
                }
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
                    complete(resolveVoice(null, results.nativeVoice(hints), cloudAttempted = false))
                }
            })
            active.startListening(voiceIntent(hints, partialResults = screen != null))
        } catch (_: RuntimeException) {
            fail("Could not start voice input. Try again.")
        }
    }

    fun confirm() {
        val pending = command ?: return
        pending.confirm()
        if (listening) stop()
    }

    fun stop() {
        if (!listening) return
        awaitResult()
        input.stop()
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
        level = 0f
        status = "Finishing transcription…"
        handler.postDelayed(timeout, 15_000)
    }

    private fun releaseInput() {
        val active = recognizer
        recognizer = null
        input.cancel()
        handler.removeCallbacks(timeout)
        active?.destroy()
        listening = false
        finishing = false
        level = 0f
        status = null
        partialTranscript = ""
    }

    fun cancel() {
        notice = null
        command?.cancel()
        command = null
        releaseInput()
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
    val planner = LocalAccountPlanner.current
    val speech = remember(context, planner) { AssistantSpeech(context, planner) }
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
internal fun rememberVoiceStart(speech: AssistantSpeech, enabled: Boolean, onType: () -> Unit, onStart: () -> Unit): () -> Unit {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (enabled && owner.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
            if (granted) onStart()
            else speech.fail("Allow microphone access to use voice input.")
        }
    }
    val planner = LocalAccountPlanner.current
    val preferences = rememberPlannerPreferences()
    var choosing by remember(speech) { mutableStateOf(false) }
    fun requestMicrophone() {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
            onStart()
        else permission.launch(Manifest.permission.RECORD_AUDIO)
    }
    if (choosing) VoiceConsentDialog(preferences, onDismiss = { choosing = false },
        onType = { choosing = false; onType() }) {
        choosing = false
        if (enabled && owner.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) requestMicrophone()
    }
    return {
        val settings = planner?.voiceSettings ?: (context.applicationContext as TimeboxApplication).voiceSettings
        if (settings.needsVoiceConsent(context)) choosing = true else requestMicrophone()
    }
}

// The composer owns permission requests and the transcript even when the dock renders the button.
internal data class DictationAction(val listening: Boolean, val enabled: Boolean, val onClick: () -> Unit)
internal val LocalDictationDock = compositionLocalOf<MutableState<DictationAction?>?> { null }

@Composable
internal fun AssistantMic(speech: AssistantSpeech, enabled: Boolean, onType: () -> Unit = {}, onDictation: (String) -> Unit) {
    val currentOnDictation by rememberUpdatedState(onDictation)
    val start = rememberVoiceStart(speech, enabled, onType) {
        speech.listen(null) { currentOnDictation(it) }
    }
    val dock = LocalDictationDock.current
    val toggle by rememberUpdatedState(if (speech.listening) speech::stop else start)
    val action = remember(speech, speech.listening, enabled, speech.finishing) {
        DictationAction(speech.listening, enabled && !speech.finishing) { toggle() }
    }
    if (dock == null) DictationButton(action, inDock = false)
    else DisposableEffect(dock, action) {
        dock.value = action
        onDispose { if (dock.value === action) dock.value = null }
    }
}

@Composable
internal fun DictationButton(action: DictationAction?, inDock: Boolean) {
    val colors = TimeboxTheme.colors
    val listening = action?.listening == true
    val modifier = if (inDock) Modifier.size(dockSlotSize).dockSurface() else Modifier.size(48.dp)
    IconButton(onClick = { action?.onClick?.invoke() }, modifier = modifier,
        enabled = action?.enabled == true,
        colors = IconButtonDefaults.iconButtonColors(contentColor = if (inDock) colors.on else colors.onVariant,
            disabledContentColor = colors.disabledContent)) {
        Icon(if (listening) Icons.Outlined.Stop else Icons.Outlined.Mic,
            contentDescription = if (listening) "Finish voice input" else "Dictate message",
            modifier = Modifier.size(if (inDock) dockIconSize else 20.dp))
    }
}

internal fun appendAssistantDictation(draft: String, transcript: String): String =
    listOf(draft.trimEnd(), transcript.trim()).filter { it.isNotEmpty() }.joinToString(" ").take(4000)
