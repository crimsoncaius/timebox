package com.timebox.android

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings

/** Only catch failures to dispatch. A successful launch says nothing about permission state. */
internal inline fun tryLaunchExternal(launch: () -> Unit): Boolean = try {
    launch()
    true
} catch (_: ActivityNotFoundException) {
    false
} catch (_: SecurityException) {
    false
}

internal fun Context.openWebLink(url: String): Boolean {
    val uri = Uri.parse(url).normalizeScheme()
    if (uri.scheme !in setOf("https", "http") || uri.host.isNullOrBlank()) return false
    return tryLaunchExternal { startActivity(Intent(Intent.ACTION_VIEW, uri)) }
}

internal enum class SystemSetting(val unavailable: String) {
    Notifications("Couldn’t open notification settings. Check Notifications in Android Settings."),
    ExactAlarms("Couldn’t open alarm settings. Check Alarms & reminders in Android Settings."),
    UsageAccess("Couldn’t open usage access. Search Android Settings for Usage access."),
    Assistant("Couldn’t open assistant settings. Check Default apps in Android Settings."),
    VoiceInput("Couldn’t open voice input settings. Check Voice input in Android Settings."),
    AppDetails("Couldn’t open app settings. Check Timebox permissions in Android Settings.");

    internal fun intents(packageName: String, sdk: Int): List<Intent> = buildList {
        val app = Uri.fromParts("package", packageName, null)
        val details = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, app)
        when (this@SystemSetting) {
            Notifications -> {
                // This filter accepts the package extra only. A data URI prevents resolution.
                add(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName))
                add(details)
            }
            ExactAlarms -> {
                if (sdk < Build.VERSION_CODES.S) return@buildList
                add(Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, app))
                add(Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM))
                add(details)
            }
            UsageAccess -> {
                // Android 9 only has the general list. Some newer devices also omit app details.
                if (sdk >= Build.VERSION_CODES.Q) add(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS, app))
                add(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS))
            }
            Assistant -> {
                add(Intent(Settings.ACTION_VOICE_INPUT_SETTINGS))
                add(Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS))
            }
            VoiceInput -> add(Intent(Settings.ACTION_VOICE_INPUT_SETTINGS))
            AppDetails -> add(details)
        }
        add(Intent(Settings.ACTION_SETTINGS))
    }
}

internal fun Context.openSystemSetting(
    setting: SystemSetting,
    launch: (Intent) -> Unit = { startActivity(it) },
): Boolean = setting.intents(packageName, Build.VERSION.SDK_INT).any { intent ->
    tryLaunchExternal { launch(intent) }
}
