package com.timebox.android

import com.timebox.android.auth.AccountBearer
import com.timebox.android.auth.AccountLease
import com.timebox.android.data.AppPreferences
import com.timebox.android.data.AppSettings
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import kotlinx.coroutines.flow.first
import com.timebox.android.ui.assistant.HttpAssistantTransport
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.runTest
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.*
import org.junit.Test

class VoiceDecisionTest {
    @Test fun prefersCloudNamesButDoesNotExecuteConflictingActions() {
        val cloud = "Start programming on the task Timebox."
        val result = resolveVoice(cloud, NativeVoice("start programming on the task time box"))
        assertEquals(cloud, result.text)
        assertNull(result.prompt(true))
        for ((first, second) in listOf(
            cloud to "stop programming on the task time box",
            "Track reading" to "Stop tracking reading",
            "Stop tracking" to "I'm reading",
            "Don't stop tracking" to "stop tracking",
            "Stop tracking" to "do not stop tracking",
            "Start tracking writing at 2:05 PM" to "Stop tracking writing or 5 PM",
        )) {
            val disputed = resolveVoice(first, NativeVoice(second))
            assertNotNull(disputed.prompt(true))
            assertNull(disputed.prompt(false))
            assertEquals(first, disputed.text)
        }
    }

    @Test fun nativeOnlyGuardsSuspiciousStopsAndMixedCommands() {
        for (text in listOf("stop tracking writing at 2 :05 p.m.", "stop programming on the task time box",
            "stop tracking at start tracking writing at 2:50 p.m.")) {
            assertNotNull(resolveVoice(null, NativeVoice(text)).prompt(true))
        }
        assertNull(resolveVoice(null, NativeVoice("Stop tracking now.")).prompt(true))
        assertNotNull(resolveVoice("Start tracking, stop tracking", null).prompt(true))
    }

    @Test fun distinguishesSpokenTimesAndDirectionsWithoutPenalizingClockFormatting() {
        for ((first, second) in listOf("15 minutes ago" to "fifty minutes ago", "11:40 PM" to "11:40 AM",
            "3:30 pm" to "3:15 pm", "15 minutes ago" to "15 minutes later", "at 5 PM" to "now",
            "1 PM to 2 PM" to "1 PM to 3 PM")) {
            assertNotNull(first, resolveVoice(first, NativeVoice(second)).prompt(true))
        }
        for ((first, second) in listOf("2:05 PM" to "2 :05 p.m.", "11:40 PM" to "1140 PM",
            "three thirty PM" to "3:30p.m.", "from 1 PM to 2 PM" to "from 1:00 p.m. to 2:00 p.m.",
            "9 15 am to 9 50 a.m." to "9:15 A-M to 9:50 A-M", "twenty-five minutes ago" to "25 mins ago")) {
            assertNull(first, resolveVoice(first, NativeVoice(second)).prompt(true))
        }
    }

    @Test fun closeAlternativesRequireClarificationButWeakAlternativesDoNotVetoClearSpeech() {
        val times = listOf("writing 15 minutes ago", "writing 50 minutes ago")
        val close = nativeVoice(times, floatArrayOf(.917f, .887f), emptyList())
        assertNotNull(resolveVoice(null, close).prompt(true))
        assertNotNull(resolveVoice(times.last(), close).prompt(true))
        assertNull(resolveVoice(times.first(), close).prompt(true))
        assertNull(nativeVoice(times, floatArrayOf(.955f, .864f), emptyList())!!.conflict)
        assertNotNull(nativeVoice(times, null, emptyList())!!.conflict)
        assertNull(nativeVoice(listOf("stop tracking", "start tracking", "self-tracking"), floatArrayOf(.921f, .856f, .871f), emptyList())!!.conflict)
    }

    @Test fun failedProviderUsesSameRecordingOrRequiresExplicitRetry() = runTest {
        val backup = NativeVoice("I'm reading")
        val fallback = transcribeRecording({ true }, { backup }) { throw IOException() }
        assertEquals(backup.text, fallback.text)
        assertEquals(localTranscriptNotice, fallback.notice)
        assertNull(fallback.prompt(true))
        var waiting = false
        val timedOut = transcribeRecording({ true }, { awaitCancellation() }, { waiting = true }) { throw IOException() }
        assertTrue(waiting)
        assertEquals(transcriptionFailed, timedOut)
        assertNotNull(timedOut.prompt(false))
        val success = transcribeRecording({ true }, { awaitCancellation() }) { "Track writing" }
        assertEquals("Track writing", success.text)
        assertNull(success.prompt(true))
    }

    @Test fun cancellationAndConsentChangesNeverReturnCommands() = runTest {
        val backup = NativeVoice("Stop tracking")
        assertEquals(settingsChanged, transcribeRecording({ false }, { backup }) { fail("Unexpected upload"); "" })
        var enabled = true
        assertEquals(settingsChanged, transcribeRecording({ enabled }, { backup }) { enabled = false; backup.text })
        try {
            transcribeRecording({ true }, { backup }) { throw CancellationException() }
            fail("Cancellation must propagate")
        } catch (_: CancellationException) {}
    }

    @Test fun microphoneLevelsFollowPcmEnergyAndStayBounded() {
        val levels = mutableListOf<Float>()
        val window = SpeechWindow { levels += it }
        for (sample in listOf(0, 4, 127)) {
            repeat(3) { window.accept(ByteArray(frameBytes) { sample.toByte() }, 0) }
        }
        assertEquals(0f, levels.first(), 0f)
        assertTrue(levels[1] > 0f && levels[1] < 1f)
        assertEquals(1f, levels.last(), 0f)
    }

    @Test fun silenceAndLongRecordingsAreBounded() {
        val silence = ByteArray(frameBytes)
        val speech = ByteArray(frameBytes) { 20 }
        val window = SpeechWindow()
        repeat(299) { assertFalse(window.accept(silence, 0)) }
        assertTrue(window.accept(silence, 0))
        assertFalse(window.heardSpeech)
        val short = SpeechWindow()
        repeat(5) { assertFalse(short.accept(speech, 0)) }
        repeat(75) { assertFalse(short.accept(silence, 0)) }
        assertFalse(short.accept(speech, 0))
        repeat(99) { assertFalse(short.accept(silence, 0)) }
        assertTrue(short.accept(silence, 0))
        assertTrue(short.heardSpeech)
        assertFalse(short.full)
        val long = SpeechWindow()
        repeat(maxFrames - 1) { assertFalse(long.accept(speech, 0)) }
        assertTrue(long.accept(speech, 0))
        assertTrue(long.full)
        assertEquals(960000, maxFrames * frameBytes)
    }

    private fun voiceSettings(url: String) = if (BuildConfig.MULTI_USER) AppSettings(url, "", null, "alice")
        else AppSettings(url, "fixture-key", null)

    private fun voiceLease(settings: AppSettings) = if (BuildConfig.MULTI_USER) AccountLease(
        UUID.randomUUID(), settings.baseUrl.toHttpUrl(), AccountBearer("fixture-session", Long.MAX_VALUE),
        { 0L }, { error("Unexpected refresh") }, { error("Unexpected denial") },
    ) else null

    @Test fun cloudDefaultsOnAndRespectsSavedPhoneOnlyChoice() = runBlocking {
        val store = SessionPreferences()
        val preferences = AppPreferences(store)
        assertTrue(preferences.settings.first().cloudTranscription)
        preferences.setPersonalSpeechHints(true)
        assertTrue(preferences.settings.first().cloudTranscription)
        store.edit { it.remove(booleanPreferencesKey("cloud_transcription")) }
        assertFalse(preferences.settings.first().cloudTranscription)
        assertTrue(preferences.settings.first().personalSpeechHints)
        store.edit {
            it[booleanPreferencesKey("cloud_transcription")] = false
            it[booleanPreferencesKey("personal_speech_hints")] = true
        }
        assertFalse(preferences.settings.first().cloudTranscription)
        preferences.setCloudTranscription(true)
        val accepted = AppPreferences(store).settings.first()
        assertTrue(accepted.cloudTranscription)
        assertFalse(accepted.personalSpeechHints)
        preferences.setPersonalSpeechHints(true)
        assertTrue(AppPreferences(store).settings.first().personalSpeechHints)
    }

    @Test fun fallbackNoticeOnlyAppearsAfterCloudFailure() {
        val local = NativeVoice("Read")
        assertNull(resolveVoice(null, local, cloudAttempted = false).notice)
        assertNull(resolveVoice("Read", local).notice)
        assertEquals(localTranscriptNotice, resolveVoice(" ", local).notice)
        assertEquals(transcriptionFailed, resolveVoice(null, null))
        assertNotNull(transcriptionFailed.notice)
        val ambiguous = resolveVoice(null, NativeVoice("Read", "Check this"))
        assertEquals("Check this", ambiguous.prompt(true))
        assertEquals(localTranscriptNotice, ambiguous.notice)
    }

    @Test fun uploadRequiresAuthenticatedSecureConnection() = runBlocking {
        val settings = voiceSettings("https://example.org/")
        assertTrue(settings.canUploadVoice())
        assertEquals(BuildConfig.DEBUG, voiceSettings("http://127.0.0.1/").canUploadVoice())
        assertTrue(settings.cloudTranscription)
        assertFalse(settings.personalSpeechHints)
        assertFalse(settings.copy(apiKey = " ", accountPartition = null).canUploadVoice())
        assertFalse(settings.copy(apiKey = "fixture-key", accountPartition = "alice").canUploadVoice())
        assertEquals(!BuildConfig.MULTI_USER, settings.copy(apiKey = "fixture-key", accountPartition = null).canUploadVoice())
        for (url in listOf("", "example.org", "http://example.org/", "https://key@example.org", "https://example.org/?key")) {
            assertFalse(settings.copy(baseUrl = url).canUploadVoice())
        }
        try {
            HttpAssistantTransport(settings.copy(cloudTranscription = false), accountClient = voiceLease(settings)?.client)
                .transcribe(byteArrayOf(1, 2), emptyList())
            fail("Disabled cloud transcription must block uploads")
        } catch (_: IllegalStateException) {}
    }

    @Test fun sendsOnlyAudioAndHintsToTimeboxAndReadsFinalText() = runBlocking {
        if (BuildConfig.MULTI_USER) {
            val settings = voiceSettings("https://voice.example.org/")
            val lease = checkNotNull(voiceLease(settings))
            val requests = java.util.concurrent.ConcurrentLinkedQueue<okhttp3.Request>()
            val client = lease.client.newBuilder().addInterceptor { chain ->
                val request = chain.request()
                requests.add(request)
                Response.Builder().request(request).code(200).protocol(Protocol.HTTP_1_1)
                    .message("fixture").body("""{"text":" Reading. "}""".toResponseBody()).build()
            }.build()
            val transport = HttpAssistantTransport(settings, accountClient = client)
            assertEquals("Reading.", transport.transcribe(byteArrayOf(1, 2, 3, 4), listOf("Timebox")))
            val request = requests.single()
            assertEquals("https://voice.example.org/assistant/transcribe", request.url.toString())
            assertEquals("POST", request.method)
            assertEquals("Bearer fixture-session", request.header("Authorization"))
            assertNull(request.header("X-API-Key"))
            val body = Buffer().also { request.body!!.writeTo(it) }.readUtf8()
            assertEquals("""{"pcm":"AQIDBA==","hints":["Timebox"]}""", body)
            lease.close()
            try {
                transport.transcribe(byteArrayOf(1, 2), emptyList())
                fail("Signed-out session uploaded a recording")
            } catch (_: IOException) {}
            assertEquals(1, requests.size)
            return@runBlocking
        }
        ServerSocket(0, 1, InetAddress.getByName("127.0.0.1")).use { server ->
            server.soTimeout = 5000
            val request = async(Dispatchers.IO) {
                server.accept().use { socket ->
                    socket.soTimeout = 5000
                    val reader = socket.getInputStream().bufferedReader()
                    val headers = generateSequence { reader.readLine() }.takeWhile { it.isNotEmpty() }.toList()
                    val size = headers.single { it.startsWith("Content-Length:", true) }.substringAfter(':').trim().toInt()
                    val body = CharArray(size) { reader.read().toChar() }.concatToString()
                    socket.getOutputStream().write("HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{\"text\":\" Reading. \"}".toByteArray())
                    headers to body
                }
            }
            val settings = voiceSettings("http://127.0.0.1:${server.localPort}/")
            val transport = HttpAssistantTransport(settings)
            assertEquals("Reading.", transport.transcribe(byteArrayOf(1, 2, 3, 4), listOf("Timebox")))
            val (headers, body) = request.await()
            assertEquals("POST /assistant/transcribe HTTP/1.1", headers.first())
            assertTrue(headers.contains("X-API-Key: fixture-key"))
            assertEquals("""{"pcm":"AQIDBA==","hints":["Timebox"]}""", body)
        }
    }
}
