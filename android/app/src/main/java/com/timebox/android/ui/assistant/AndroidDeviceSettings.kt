package com.timebox.android.ui.assistant

import androidx.core.app.NotificationManagerCompat
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.CheckInPreferences
import com.timebox.android.reminders.DailyReminderSettings
import com.timebox.android.reminders.PlannedBlockReminderSettings
import kotlinx.coroutines.flow.first
import kotlinx.serialization.json.*
import java.time.format.DateTimeFormatter

private val clock = DateTimeFormatter.ofPattern("HH:mm")

/** The report sent with each message so the Assistant can read device-local settings (ADR 0023). */
internal fun deviceSettingsJson(
    keepAwake: Boolean, checkIn: CheckInPreferences, daily: DailyReminderSettings,
    planned: PlannedBlockReminderSettings, notificationsAllowed: Boolean,
): JsonObject = buildJsonObject {
    put("focus_keep_awake", keepAwake)
    putJsonObject("inactivity_prompts") { put("enabled", checkIn.enabled); put("threshold_minutes", checkIn.thresholdMinutes) }
    putJsonObject("daily_reminders") {
        putJsonObject("planning") { put("enabled", daily.planning.enabled); put("time", daily.planning.time.format(clock)) }
        putJsonObject("review") { put("enabled", daily.review.enabled); put("time", daily.review.time.format(clock)) }
    }
    putJsonObject("planned_block_reminders") { put("enabled", planned.enabled); put("lead_minutes", planned.leadMinutes) }
    put("notifications_allowed", notificationsAllowed)
}

internal fun CheckInPreferences.with(change: DeviceSettingChange) =
    copy(enabled = change.enabled ?: enabled, thresholdMinutes = change.thresholdMinutes ?: thresholdMinutes)

internal fun DailyReminderSettings.with(change: DeviceSettingChange): DailyReminderSettings {
    val planning = change.setting == "day_planning_reminder"
    val current = if (planning) this.planning else review
    val next = current.copy(enabled = change.enabled ?: current.enabled, time = change.time ?: current.time)
    return if (planning) copy(planning = next) else copy(review = next)
}

internal fun PlannedBlockReminderSettings.with(change: DeviceSettingChange) =
    copy(enabled = change.enabled ?: enabled, leadMinutes = change.leadMinutes ?: leadMinutes)

/** Applies confirmed device-local setting proposals through the same owners as Settings. */
class AndroidDeviceSettings(private val app: TimeboxApplication) : DeviceSettingsPort {
    override suspend fun snapshot() = deviceSettingsJson(
        app.focusController.state.value.wake, app.activityRepository.checkInPreferences(),
        app.repository.dailyReminders.first(), app.repository.plannedBlockReminders.first(),
        NotificationManagerCompat.from(app).areNotificationsEnabled(),
    )

    override suspend fun apply(change: DeviceSettingChange) {
        when (change.setting) {
            "focus_keep_awake" -> {
                app.focusController.setWake(checkNotNull(change.enabled))
                check(app.focusController.state.value.error == null) { "Focus preference was not saved." }
            }
            "inactivity_prompts" -> {
                val next = app.activityRepository.checkInPreferences().with(change)
                app.activityRepository.setCheckInPreferences(next)
                check(app.activityRepository.checkInPreferences() == next) { "Check-in preference was not saved." }
                app.checkIns.settingsChanged()
            }
            // Reminder schedulers follow these preference flows, as when changed in Settings.
            "day_planning_reminder", "day_review_reminder" ->
                app.repository.setDailyReminders(app.repository.dailyReminders.first().with(change))
            "planned_block_reminders" ->
                app.repository.setPlannedBlockReminders(app.repository.plannedBlockReminders.first().with(change))
            else -> error("Unsupported device setting")
        }
    }
}
