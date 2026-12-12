package com.timebox.android

import android.content.Intent
import android.speech.RecognizerIntent

internal fun voiceIntent(partialResults: Boolean = false) = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
    putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
    putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, partialResults)
    putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
}
