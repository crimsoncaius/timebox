package com.timebox.android.ui.day

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.timebox.android.TimeboxApplication
import com.timebox.android.SystemSetting
import com.timebox.android.openSystemSetting
import com.timebox.android.data.CheckInPreferences
import kotlinx.coroutines.launch
import com.timebox.android.ui.components.*
import com.timebox.android.ui.theme.TimeboxTheme

internal val CheckInThresholdPresets = listOf(15, 30, 45, 60, 90, 120, 180, 240, 360, 480)

internal fun checkInThresholdLabel(minutes: Int): String = when {
    minutes < 60 -> "$minutes minutes"
    minutes % 60 == 0 -> if (minutes == 60) "1 hour" else "${minutes / 60} hours"
    else -> "${minutes / 60} h ${minutes % 60} min"
}

/** Inactivity check-in rows for the Settings "Focus & check-ins" group. */
@Composable fun CheckInSettingRows() {
    val context = LocalContext.current
    val app = context.applicationContext as TimeboxApplication
    val repository = app.activityRepository
    val status by app.checkIns.status.collectAsState()
    val state by repository.state.collectAsState()
    val settings = state.checkInPreferences
    val scope = rememberCoroutineScope()
    var choosingThreshold by remember { mutableStateOf(false) }
    fun save(next: CheckInPreferences) = scope.launch {
        repository.setCheckInPreferences(next)
        app.checkIns.settingsChanged()
    }
    SettingRow(title = "Inactivity check-ins") {
        TimeboxSwitch(checked = settings.enabled, onCheckedChange = { save(settings.copy(enabled = it)) }, label = "Inactivity check-ins")
    }
    Box(Modifier.alpha(if (settings.enabled) 1f else 0.5f)) {
        SettingRow(title = "Check in after") {
            ContextualHelp("Check in after", "How long the device must be idle before asking.")
            Box {
                TextButton(enabled = settings.enabled, onClick = { choosingThreshold = true }) {
                    Text(checkInThresholdLabel(settings.thresholdMinutes))
                }
                DropdownMenu(expanded = choosingThreshold, onDismissRequest = { choosingThreshold = false }) {
                    (CheckInThresholdPresets + settings.thresholdMinutes).distinct().sorted().forEach { minutes ->
                        DropdownMenuItem(
                            text = { Text(checkInThresholdLabel(minutes)) },
                            onClick = {
                                choosingThreshold = false
                                save(settings.copy(thresholdMinutes = minutes))
                            },
                        )
                    }
                }
            }
        }
    }
    var usageUnavailable by remember { mutableStateOf(false) }
    SettingRow(title = "Usage access", description = status) {
        if (android.os.Build.VERSION.SDK_INT >= 28) TextButton(onClick = {
            usageUnavailable = !context.openSystemSetting(SystemSetting.UsageAccess)
        }) { Text("Manage") }
    }
    if (usageUnavailable) {
        Text(SystemSetting.UsageAccess.unavailable, color = TimeboxTheme.colors.error, style = TimeboxTheme.type.bodySmall)
    }
    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
        Text("How check-ins work", style = TimeboxTheme.type.label)
        ContextualHelp("How check-ins work", "Ask whether an activity is still going after a quiet stretch. Usage access lets Android report screen-off intervals; lack of touch while the screen is on does not count. Missing history is unknown. Checks may be delayed by battery policy or until you return. Leaving Timebox or missing usage events does not count as inactivity. Allow or block system check-ins in Notifications settings; the in-app question remains available either way.")
    }
}
