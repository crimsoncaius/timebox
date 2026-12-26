package com.timebox.android

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.net.ConnectivityManager
import android.os.Build
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.system.Os
import android.system.OsConstants
import androidx.annotation.RequiresApi
import com.timebox.android.data.AppSettings
import com.timebox.android.ui.assistant.AssistantScreenContext
import com.timebox.android.ui.assistant.HttpAssistantTransport
import kotlin.math.sqrt
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

internal suspend fun transcribeRecording(unchanged: suspend () -> Boolean, local: suspend () -> NativeVoice?,
                                         onFallback: () -> Unit = {}, upload: suspend () -> String): VoiceResult = coroutineScope {
    if (!unchanged()) return@coroutineScope settingsChanged
    val backup = async { withTimeoutOrNull(2_000) { local() } }
    val text = try {
        upload()
    } catch (cancelled: CancellationException) {
        throw cancelled
    } catch (_: Exception) { null }
    if (text.isNullOrBlank() && !backup.isCompleted) onFallback()
    val native = backup.await()
    if (unchanged()) resolveVoice(text, native) else settingsChanged
}

private const val sampleRate = 16_000
internal const val frameBytes = sampleRate * 2 / 50
internal const val maxFrames = 30 * 50

internal class SpeechWindow(private val onLevel: ((Float) -> Unit)? = null) {
    private var voiced = 0
    private var quiet = 0
    private var frames = 0
    val heardSpeech get() = voiced >= 5
    val full get() = frames >= maxFrames

    fun accept(audio: ByteArray, offset: Int): Boolean {
        var energy = 0L
        for (index in offset until offset + frameBytes step 2) {
            val sample = (audio[index + 1].toInt() shl 8) or (audio[index].toInt() and 255)
            energy += sample * sample
        }
        frames++
        if (frames % 3 == 0) {
            onLevel?.invoke((sqrt(energy.toFloat() / (frameBytes / 2)) / 4_000f).coerceAtMost(1f))
        }
        if (energy >= 200L * 200 * (frameBytes / 2)) {
            voiced++
            quiet = 0
        } else quiet++
        return full || if (heardSpeech) quiet >= 100 else frames >= 300
    }
}

internal class VoiceInput(context: Context, private val planner: AccountPlanner?, private val onFallback: () -> Unit) {
    private val app = context.applicationContext as TimeboxApplication
    private var cloud: CloudVoiceCapture? = null
    private var offline = false
    var hints = emptyList<String>()
        private set

    fun startCloud(screen: AssistantScreenContext?, onFinishing: () -> Unit, onPartial: (String) -> Unit,
                   onResult: (VoiceResult) -> Unit, onLevel: ((Float) -> Unit)? = null, submitted: (() -> Boolean)? = null): Boolean {
        val settings = if (BuildConfig.MULTI_USER) {
            check(planner != null && planner === app.accountPlanner.value && planner.lease.active)
            planner.voiceSettings
        } else app.voiceSettings
        hints = app.voiceHints(settings, screen, planner)
        offline = app.getSystemService(ConnectivityManager::class.java).activeNetwork == null
        if ((offline && submitted == null) || Build.VERSION.SDK_INT < 33 || !settings.cloudTranscription || !settings.canUploadVoice()) return false
        val capture = CloudVoiceCapture(app, settings, hints, planner)
        cloud = capture
        capture.start(onFinishing, onPartial, onLevel, onFallback, onResult) { pcm ->
            if (submitted?.invoke() != true) false
            else (planner?.localCommands ?: app.assistant.local)?.audio(pcm, screen) == true
        }
        return true
    }

    fun nativeRecognizer(): SpeechRecognizer? = when {
        offline && Build.VERSION.SDK_INT >= 31 && SpeechRecognizer.isOnDeviceRecognitionAvailable(app) ->
            SpeechRecognizer.createOnDeviceSpeechRecognizer(app)
        SpeechRecognizer.isRecognitionAvailable(app) -> SpeechRecognizer.createSpeechRecognizer(app)
        else -> null
    }

    fun stop() { cloud?.stop() }
    fun cancel() {
        cloud?.cancel()
        cloud = null
        hints = emptyList()
    }
}

private class CloudVoiceCapture(private val app: TimeboxApplication, private val settings: AppSettings,
                                private val hints: List<String>, private val planner: AccountPlanner?) {
    @Volatile private var stopped = false
    private var job: Job? = null

    fun stop() { stopped = true }
    fun cancel() { job?.cancel() }

    private suspend fun unchanged(): Boolean {
        val current = if (BuildConfig.MULTI_USER) {
            if (planner == null || planner !== app.accountPlanner.value || !planner.lease.active) return false
            planner.voiceSettings
        } else app.repository.settings.first()
        return current.copy(darkTheme = settings.darkTheme) == settings
    }

    @RequiresApi(33)
    fun start(onFinishing: () -> Unit, onPartial: (String) -> Unit, onLevel: ((Float) -> Unit)?, onFallback: () -> Unit, onResult: (VoiceResult) -> Unit, save: (ByteArray) -> Boolean) {
        job = CoroutineScope(Dispatchers.Main).launch {
            val result = try {
                val backup = LocalBackup(app, hints) { if (job?.isActive == true) onPartial(it) }
                try {
                    backup.start()
                    val window = if (onLevel == null) SpeechWindow() else SpeechWindow { level -> launch { onLevel(level) } }
                    val pcm = withContext(Dispatchers.IO) { record(window, backup) }
                    backup.finish()
                    onFinishing()
                    when {
                        window.full -> VoiceResult(error = "Recording reached 30 seconds. Try a shorter request.")
                        !window.heardSpeech -> VoiceResult(error = "No speech heard. Try again.")
                        else -> transcribeRecording(::unchanged, backup::await, onFallback) {
                            HttpAssistantTransport(settings, accountClient = planner?.lease?.client).transcribe(pcm, hints)
                        }.let { result ->
                            if (result == transcriptionFailed && unchanged() && save(pcm))
                                VoiceResult(error = com.timebox.android.ui.assistant.voicePending)
                            else result
                        }
                    }
                } finally { backup.close() }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) { VoiceResult(error = "Could not record audio. Try again or type instead.") }
            ensureActive()
            onResult(result)
        }
    }

    @SuppressLint("MissingPermission")
    @RequiresApi(33)
    private suspend fun record(window: SpeechWindow, backup: LocalBackup): ByteArray {
        val pcm = ByteArray(maxFrames * frameBytes)
        val channel = AudioFormat.CHANNEL_IN_MONO
        val format = AudioFormat.ENCODING_PCM_16BIT
        val minimum = AudioRecord.getMinBufferSize(sampleRate, channel, format)
        check(minimum > 0)
        val mic = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, sampleRate, channel, format, maxOf(minimum, frameBytes * 8))
        var size = 0
        try {
            currentCoroutineContext().ensureActive()
            if (!stopped) {
                mic.startRecording()
                check(mic.recordingState == AudioRecord.RECORDSTATE_RECORDING)
            }
            while (!stopped) {
                currentCoroutineContext().ensureActive()
                val count = mic.read(pcm, size, frameBytes - size % frameBytes)
                check(count > 0)
                size += count
                if (size % frameBytes == 0) {
                    backup.write(pcm, size - frameBytes)
                    if (window.accept(pcm, size - frameBytes)) break
                }
            }
        } finally { mic.release() }
        return pcm.copyOf(size - size % frameBytes)
    }
}

@RequiresApi(33)
private class LocalBackup(private val context: Context, private val hints: List<String>,
                          private val onPartial: (String) -> Unit) : RecognitionListener {
    private var recognizer: SpeechRecognizer? = null
    private var pipe: Array<ParcelFileDescriptor>? = null
    private val result = CompletableDeferred<NativeVoice?>()
    private val segments = mutableListOf<NativeVoice>()
    private var finished = false

    fun start() {
        try {
            if (!SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) {
                result.complete(null)
                return
            }
            val ends = ParcelFileDescriptor.createPipe()
            pipe = ends
            Os.fcntlInt(ends[1].fileDescriptor, OsConstants.F_SETFL, OsConstants.O_NONBLOCK)
            val active = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
            recognizer = active
            active.setRecognitionListener(this)
            active.startListening(voiceIntent(hints, partialResults = true).apply {
                putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, ends[0])
                putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
                putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
                putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, sampleRate)
                putExtra(RecognizerIntent.EXTRA_SEGMENTED_SESSION, RecognizerIntent.EXTRA_AUDIO_SOURCE)
            })
        } catch (_: Exception) { close() }
    }

    fun write(pcm: ByteArray, offset: Int) {
        if (result.isCompleted) return
        try {
            if (Os.write(pipe!![1].fileDescriptor, pcm, offset, frameBytes) != frameBytes) result.complete(null)
        } catch (_: Exception) { result.complete(null) }
    }

    fun finish() {
        finished = true
        if (result.isCompleted) close() else pipe?.get(1)?.close()
    }

    suspend fun await(): NativeVoice? {
        val final = result.await() ?: return null
        return try {
            ParcelFileDescriptor.AutoCloseInputStream(pipe!![0].dup()).use { if (it.available() == 0) final else null }
        } catch (_: Exception) { null }
    }

    fun close() {
        result.complete(null)
        runCatching { recognizer?.destroy() }
        recognizer = null
        pipe?.forEach { runCatching { it.close() } }
        pipe = null
    }

    override fun onPartialResults(partialResults: Bundle?) {
        if (!finished && !result.isCompleted) partialResults.voiceTranscript(hints)?.let(onPartial)
    }
    override fun onSegmentResults(segmentResults: Bundle) {
        if (!result.isCompleted) segmentResults.nativeVoice(hints)?.let(segments::add)
    }
    override fun onEndOfSegmentedSession() {
        result.complete(if (finished && segments.isNotEmpty()) NativeVoice(segments.joinToString(" ") { it.text },
            segments.firstNotNullOfOrNull { it.conflict }) else null)
    }
    override fun onResults(results: Bundle?) { result.complete(if (finished) results.nativeVoice(hints) else null) }
    override fun onError(error: Int) { result.complete(null) }
    override fun onReadyForSpeech(params: Bundle?) {}
    override fun onBeginningOfSpeech() {}
    override fun onRmsChanged(rmsdB: Float) {}
    override fun onBufferReceived(buffer: ByteArray?) {}
    override fun onEndOfSpeech() {}
    override fun onEvent(eventType: Int, params: Bundle?) {}
}
