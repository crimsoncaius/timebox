package com.timebox.android.ui.workouts

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.media.ToneGenerator
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import com.timebox.android.data.workouts.WorkoutRest

class WorkoutRestReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        intent.getStringExtra(RestToken)?.let { playWorkoutRestAlert(context, it) }
    }
}

private const val RestToken = "rest-token"
private const val LastAlert = "last-alert"

internal fun WorkoutRest.alertToken() = "$deadline:$exercise"

internal fun scheduleWorkoutRestAlert(context: Context, timer: WorkoutRest?) {
    val alarms = context.getSystemService(AlarmManager::class.java)
    val prefs = workoutDevicePreferences(context)
    val token = timer?.alertToken()
    val alarm = PendingIntent.getBroadcast(context, 0,
        Intent(context, WorkoutRestReceiver::class.java).putExtra(RestToken, token),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    if (timer == null || (!prefs.getBoolean("sound", false) && !prefs.getBoolean("vibrate", false))) {
        alarms.cancel(alarm)
        prefs.edit().remove(RestToken).apply()
        return
    }
    if (prefs.getString(LastAlert, null) == token || timer.deadline * 1000 <= System.currentTimeMillis()) return
    prefs.edit().putString(RestToken, token).apply()
    val deadline = timer.deadline * 1000
    try {
        if (Build.VERSION.SDK_INT < 31 || alarms.canScheduleExactAlarms()) {
            alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, deadline, alarm)
        } else {
            alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, deadline, alarm)
        }
    } catch (_: SecurityException) {
        alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, deadline, alarm)
    }
}

internal fun playWorkoutRestAlert(context: Context, token: String) {
    val prefs = workoutDevicePreferences(context)
    if (prefs.getString(RestToken, null) != token || prefs.getString(LastAlert, null) == token) return
    prefs.edit().remove(RestToken).putString(LastAlert, token).apply()
    if (prefs.getBoolean("sound", false)) {
        runCatching { ToneGenerator(AudioManager.STREAM_NOTIFICATION, 75) }.getOrNull()?.let {
            it.startTone(ToneGenerator.TONE_PROP_ACK, 300)
            Handler(Looper.getMainLooper()).postDelayed({ it.release() }, 350)
        }
    }
    if (prefs.getBoolean("vibrate", false)) {
        @Suppress("DEPRECATION")
        (context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator)
            ?.vibrate(VibrationEffect.createOneShot(300, VibrationEffect.DEFAULT_AMPLITUDE))
    }
}
