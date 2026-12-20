package com.timebox.android.quicktracking

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.SpeechRecognizer
import com.timebox.android.AccountPlanner
import com.timebox.android.VoiceInput
import com.timebox.android.VoiceResult
import com.timebox.android.nativeVoice
import com.timebox.android.resolveVoice
import com.timebox.android.voiceIntent
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/** Process-owned: leaving capture stops the microphone, but retains its final transcription. */
class QuickTrackingSpeech internal constructor(private val context: Context, private val capture: QuickTrackingController,
                                              planner: AccountPlanner? = null) : RecognitionListener {
    var listening by mutableStateOf(false)
        private set
    var status by mutableStateOf<String?>(null)
    var notice by mutableStateOf<String?>(null)
    var settings by mutableStateOf<Intent?>(null)
    private var recognizer: SpeechRecognizer? = null
    private val input = VoiceInput(context, planner) { notice = com.timebox.android.tryingLocalNotice }
    private var generation = 0
    private var source = "assistant"
    var finishing by mutableStateOf(false)
        private set
    var level by mutableFloatStateOf(0f)
        private set
    private val handler = Handler(Looper.getMainLooper())
    private val timeout = Runnable {
        release()
        status = "Speech recognition did not finish. Try again."
        capture.captureFailed(status!!, source)
    }

    fun listen(source: String) {
        if (listening || capture.state.value.busy) return
        this.source = source
        capture.edit("")
        notice = null
        settings = null
        status = "Listening…"
        listening = true
        val current = ++generation
        try {
            fun updateLevel(value: Float) {
                if (current == generation && !finishing) level = value.coerceIn(0f, 1f)
            }
            if (input.startCloud(null, ::awaitResult, {}, ::complete, ::updateLevel)) return
            recognizer = input.nativeRecognizer() ?: run {
                release()
                status = "Speech recognition is unavailable. Check your voice input settings."
                settings = Intent(Settings.ACTION_VOICE_INPUT_SETTINGS)
                capture.captureFailed(status!!, source)
                return
            }
            recognizer!!.also {
                it.setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) { if (current == generation) this@QuickTrackingSpeech.onReadyForSpeech(params) }
                    override fun onBeginningOfSpeech() {}
                    override fun onRmsChanged(rmsdB: Float) = updateLevel(rmsdB / 10f)
                    override fun onBufferReceived(buffer: ByteArray?) {}
                    override fun onEndOfSpeech() { if (current == generation) this@QuickTrackingSpeech.onEndOfSpeech() }
                    override fun onError(error: Int) { if (current == generation) this@QuickTrackingSpeech.onError(error) }
                    override fun onResults(results: Bundle?) { if (current == generation) this@QuickTrackingSpeech.onResults(results) }
                    override fun onPartialResults(partialResults: Bundle?) {}
                    override fun onEvent(eventType: Int, params: Bundle?) {}
                })
                it.startListening(voiceIntent(input.hints))
            }
        } catch (error: Exception) {
            release()
            status = "Could not start the microphone. Try again."
            capture.captureFailed(status!!, source, error)
        }
    }

    fun finish() {
        if (!listening || finishing) return
        awaitResult()
        input.stop()
        try { recognizer?.stopListening() }
        catch (error: Exception) {
            release(); status = "Speech recognition could not finish. Try again."
            capture.captureFailed(status!!, source, error)
        }
    }

    private fun awaitResult() {
        if (!listening || finishing) return
        finishing = true
        status = "Finishing transcription…"
        handler.postDelayed(timeout, 15_000)
    }

    fun cancel() {
        if (!listening) return
        release()
        status = "Listening stopped. Tap Retry when ready."
    }

    private fun release() {
        notice = null
        generation++
        listening = false
        level = 0f
        finishing = false
        handler.removeCallbacks(timeout)
        input.cancel()
        recognizer?.destroy()
        recognizer = null
    }

    override fun onReadyForSpeech(params: Bundle?) { if (!finishing) status = "Listening…" }
    override fun onBeginningOfSpeech() {}
    override fun onRmsChanged(rmsdB: Float) {}
    override fun onBufferReceived(buffer: ByteArray?) {}
    override fun onEndOfSpeech() = awaitResult()
    override fun onError(error: Int) {
        if (!listening) return
        release()
        settings = if (error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS)
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${context.packageName}")) else null
        status = when (error) {
            SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "No speech heard. Try again."
            SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Microphone permission is required. Enable it in app settings."
            else -> "Speech recognition could not finish. Try again."
        }
        capture.captureFailed(status!!, source, SpeechCaptureException(error))
    }
    override fun onResults(results: Bundle?) {
        if (!listening) return
        complete(resolveVoice(null, results.nativeVoice(input.hints), cloudAttempted = false))
    }

    private fun complete(result: VoiceResult) {
        if (!listening) return
        release()
        notice = result.notice
        status = result.prompt(command = true)
        if (status != null) capture.captureFailed(status!!, source) else capture.submit(result.text, source)
    }
    override fun onPartialResults(partialResults: Bundle?) {}
    override fun onEvent(eventType: Int, params: Bundle?) {}
}
