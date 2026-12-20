package com.timebox.android

import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import com.timebox.android.data.AppSettings
import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.data.remote.ActivitySnapshotDto
import com.timebox.android.ui.assistant.AssistantScreenContext
import okhttp3.HttpUrl.Companion.toHttpUrl

private const val maxResults = 5
private val appTerms = listOf("Timebox", "Ask Timebox", "Tasks", "Chronicle", "Quick Tracking", "Ready to Plan", "Task Types", "Time Goals")

internal fun AppSettings.needsVoiceConsent(context: android.content.Context): Boolean =
    !cloudVoiceConsent && Build.VERSION.SDK_INT >= 33 && canUploadVoice() &&
        context.getSystemService(android.net.ConnectivityManager::class.java).activeNetwork != null

internal fun AppSettings.canUploadVoice(): Boolean {
    if (BuildConfig.MULTI_USER) {
        if (accountPartition.isNullOrBlank() || apiKey.isNotBlank()) return false
    } else if (accountPartition != null || apiKey.isBlank()) return false
    val url = try { ApiFactory.validatedBaseUrl(baseUrl).toHttpUrl() } catch (_: IllegalArgumentException) { return false }
    return url.isHttps || (BuildConfig.DEBUG && (url.host == "127.0.0.1" ||
        (url.host == "10.0.2.2" && Build.FINGERPRINT.startsWith("google/sdk_gphone"))))
}

internal fun TimeboxApplication.voiceHints(settings: AppSettings, screen: AssistantScreenContext?, planner: AccountPlanner?): List<String> {
    if (Build.VERSION.SDK_INT < 33 || !settings.personalSpeechHints) return appTerms
    val activities = if (BuildConfig.MULTI_USER) requireNotNull(planner).activityRepository else activityRepository
    return personalVoiceHints(activities.state.value.snapshot, screen)
}

internal fun personalVoiceHints(snapshot: ActivitySnapshotDto?, screen: AssistantScreenContext?): List<String> = sequence {
    yieldAll(appTerms)
    screen?.let { yieldAll((it.tasks + it.habits).take(10).map { row -> row.label }) }
    if (snapshot != null) {
        for (block in listOfNotNull(snapshot.current) + snapshot.records.takeLast(8).asReversed()) {
            yield(block.taskType.name.substringAfterLast('/'))
            block.name?.let { yield(it) }
            block.task?.let { yield(it.title) }
        }
        for (type in snapshot.taskTypes) yield(type.name.substringAfterLast('/'))
    }
}.map { it.trim() }.filter { it.length in 2..64 && !it.equals("unspecified", true) && it.none(Char::isISOControl) }
    .distinctBy { it.lowercase() }.take(40).toList()

internal fun voiceIntent(hints: List<String> = emptyList(), partialResults: Boolean = false) = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
    putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
    putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, partialResults)
    putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, maxResults)
    if (Build.VERSION.SDK_INT >= 33) putStringArrayListExtra(RecognizerIntent.EXTRA_BIASING_STRINGS, ArrayList(hints))
}

internal fun Bundle?.voiceTranscript(hints: List<String>) = selectTranscript(
    this?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION).orEmpty(),
    this?.getFloatArray(SpeechRecognizer.CONFIDENCE_SCORES), hints,
)

internal fun selectTranscript(results: List<String>, scores: FloatArray?, hints: List<String>): String? {
    val first = results.firstOrNull()?.trim()?.takeIf { it.isNotEmpty() } ?: return null
    val best = scores?.firstOrNull()?.takeIf { it in 0f..1f } ?: return first
    val words = first.lowercase().split(' ')
    for (index in 1 until minOf(results.size, scores.size, maxResults)) {
        val score = scores[index]
        if (score !in 0f..1f || score < best - 0.10f) continue
        val candidate = results[index].trim()
        val other = candidate.lowercase().split(' ')
        if (words.size != other.size + 1) continue
        val changed = other.indices.firstOrNull { words[it] != other[it] } ?: continue
        val left = words[changed]
        val right = words[changed + 1]
        val name = other[changed]
        if (name != "timebox" && words.getOrNull(changed - 1) !in nameIntroducers) continue
        if (left.length < 3 || right.length < 3 || left in protectedWords || right in protectedWords) continue
        if (name == left + right && name.all(Char::isLetter) && hints.any { it.equals(name, true) } &&
            words.drop(changed + 2) == other.drop(changed + 1)) return candidate
    }
    return first
}

private val nameIntroducers = setOf("task", "habit", "called", "named")
private val protectedWords = setOf("not", "never", "now", "start", "stop", "track", "switch", "cancel")
