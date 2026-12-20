package com.timebox.android

import android.os.Bundle
import android.speech.SpeechRecognizer

internal data class NativeVoice(val text: String, val conflict: String? = null)
internal data class VoiceResult(val text: String = "", val conflict: String? = null, val error: String? = null,
                                val notice: String? = null) {
    fun prompt(command: Boolean) = error ?: conflict?.takeIf { command }
}

internal const val tryingLocalNotice = "Cloud transcription failed. Trying on your phone…"
internal const val localTranscriptNotice = "Cloud transcription failed. Your phone transcribed the audio instead."
internal val transcriptionFailed = VoiceResult(
    error = "Couldn’t transcribe that. Try again or type instead.",
    notice = "Cloud transcription failed. No on-device transcript was available.",
)
internal val settingsChanged = VoiceResult(error = "Voice settings changed. Try again.")
private const val actionPrompt = "Did you mean start or stop? Say it again or type the request."
private const val timePrompt = "Which time did you mean? Say it again or type the request."
private const val negationPrompt = "Did you want to do that? Say it again or type the request."

internal fun Bundle?.nativeVoice(hints: List<String>): NativeVoice? = nativeVoice(
    this?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION).orEmpty(),
    this?.getFloatArray(SpeechRecognizer.CONFIDENCE_SCORES), hints,
)

internal fun nativeVoice(results: List<String>, scores: FloatArray?, hints: List<String>): NativeVoice? {
    val text = selectTranscript(results, scores, hints) ?: return null
    val best = scores?.firstOrNull()?.takeIf { it in 0f..1f }
    val conflict = (1 until minOf(results.size, 5)).firstNotNullOfOrNull { index ->
        val score = scores?.getOrNull(index)
        if (best != null && score != null && score in 0f..1f && score < best - .05f) null
        else results[index].takeIf { it.isNotBlank() }?.let { disagreement(text, it) }
    }
    return NativeVoice(text, conflict)
}

internal fun resolveVoice(cloud: String?, native: NativeVoice?, cloudAttempted: Boolean = true): VoiceResult {
    val primary = cloud?.takeIf { it.isNotBlank() }
    val text = primary ?: native?.text ?: return if (cloudAttempted) transcriptionFailed else VoiceResult(error = "No speech heard. Try again.")
    val conflict = when {
        starts.containsMatchIn(text) && stops.containsMatchIn(text) -> actionPrompt
        primary != null && native != null -> disagreement(primary, native.text)
            ?: actionPrompt.takeIf { stops.containsMatchIn(primary) != stops.containsMatchIn(native.text) }
        primary == null && riskyStop.containsMatchIn(text) -> actionPrompt
        primary == null -> native?.conflict
        else -> null
    }
    return VoiceResult(text, conflict, notice = localTranscriptNotice.takeIf { cloudAttempted && primary == null })
}

private val starts = Regex("""\b(start(ed|ing)?|begin|began|switch)\b|^(track|record)\b""", RegexOption.IGNORE_CASE)
private val stops = Regex("""\b(stop(ped|ping)?|finish(ed)?|end(ed)?)\b""", RegexOption.IGNORE_CASE)
private val negated = Regex("""\b(not|never|don['’]?t|do not|no|cancel)\b""", RegexOption.IGNORE_CASE)
private val riskyStop = Regex("""^stop\s+(?:tracking\s+(?!(?:now|at|since|from|please|this|it)\b)[a-z]+|.+\bon (?:the )?task\b)""", RegexOption.IGNORE_CASE)

private fun disagreement(first: String, other: String): String? = when {
    negated.containsMatchIn(first) != negated.containsMatchIn(other) -> negationPrompt
    (stops.containsMatchIn(first) && starts.containsMatchIn(other)) ||
        (starts.containsMatchIn(first) && stops.containsMatchIn(other)) -> actionPrompt
    times(first) != times(other) -> timePrompt
    else -> null
}

private val numbers = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(' ')
    .withIndex().associate { it.value to it.index } + mapOf("twenty" to 20, "thirty" to 30, "forty" to 40, "fifty" to 50, "sixty" to 60)
private val spokenNumber = Regex("""\b(${numbers.keys.joinToString("|")})\b""")
private val meridiem = Regex("""(?<![a-z])([ap])[.\s-]*m\b\.?""")
private val compound = Regex("""\b([2-5])0[ -]([1-9])\b""")
private val timeValue = Regex("""\b(?:(\d{1,2})\s*:\s*(\d{2})\s*(am|pm)?|(\d{1,2})\s*(\d{2})?\s*(am|pm)|(\d+)\s*(minutes?|mins?|hours?|hrs?|seconds?|secs?))\b""")
private val timeDirection = Regex("""\b(ago|later|earlier|before|after|tomorrow|yesterday)\b""")

private fun times(text: String): List<String> {
    val digits = spokenNumber.replace(meridiem.replace(text.lowercase(), "$1m")) { numbers.getValue(it.value).toString() }
    val normalized = compound.replace(digits, "$1$2")
    val values = timeValue.findAll(normalized).map { match ->
        val parts = match.groupValues
        when {
            parts[7].isNotEmpty() -> parts[7] + parts[8].first()
            else -> {
                val hour = (parts[1] + parts[4]).toInt()
                val minute = (parts[2] + parts[5]).ifEmpty { "00" }
                "$hour:$minute${parts[3]}${parts[6]}"
            }
        }
    }.toList()
    return values + timeDirection.findAll(normalized).map { it.value }
}
