package com.timebox.android.ui

import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.components.SheetPrimary
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import com.timebox.android.BuildConfig
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.AppPreferences
import kotlinx.coroutines.launch

@Composable
internal fun VoiceConsentDialog(preferences: AppPreferences, onDismiss: () -> Unit, onType: () -> Unit, onAccepted: () -> Unit) {
    val app = LocalContext.current.applicationContext as TimeboxApplication
    val scope = rememberCoroutineScope()
    var saving by remember { mutableStateOf(false) }
    fun accept() {
        if (saving) return
        saving = true
        scope.launch {
            preferences.acceptCloudVoice()
            // Legacy capture reads the application cache, updated asynchronously by DataStore.
            if (!BuildConfig.MULTI_USER) app.awaitVoiceConsent()
            onAccepted()
        }
    }
    TimeboxDialog(
        title = "Use voice input?",
        body = "Timebox sends up to 30 seconds of audio to Microsoft via OpenRouter for transcription. If that fails, your phone tries automatically. Continuing resets personal voice hints.",
        onDismiss = onDismiss,
        kicker = "Voice",
        dismissLabel = "Type instead",
        onCancel = onType,
        busy = saving,
        primary = SheetPrimary.Action("Continue", ::accept),
    )
}
