package com.timebox.android.ui.chronicle

import android.app.AppOpsManager
import android.app.KeyguardManager
import android.app.usage.UsageEvents.Event
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.PowerManager
import android.os.Process
import android.provider.Settings
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import java.util.concurrent.TimeUnit

@Suppress("DEPRECATION")
internal fun Context.canReadUsage() = getSystemService(AppOpsManager::class.java)
    .checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), packageName) == AppOpsManager.MODE_ALLOWED

// Resolve on each report so a new launcher is picked up without restarting Timebox.
// CATEGORY_LAUNCHER would match ordinary apps such as Camera and Phone.
@Suppress("DEPRECATION")
internal fun Context.usageExclusions(): Set<String> = buildSet {
    addAll(defaultUsageExclusions)
    add(packageName)
    val home = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
    packageManager.queryIntentActivities(home, PackageManager.MATCH_DEFAULT_ONLY)
        .mapTo(this) { it.activityInfo.packageName }
    val systemSettings = PackageManager.MATCH_DEFAULT_ONLY or PackageManager.MATCH_SYSTEM_ONLY
    packageManager.queryIntentActivities(Intent(Settings.ACTION_SETTINGS), systemSettings)
        .mapTo(this) { it.activityInfo.packageName }
}

@Suppress("DEPRECATION")
private fun Context.liveUsage(
    from: Long, through: Long, now: Long, excludedPackages: Set<String>,
): Map<Long, UsageSnapshot> {
    // Include events on either side of midnight and clip after resolving sessions.
    val end = minOf(now, through + UTC_DAY_MS)
    val begin = from - UTC_DAY_MS
    // A backwards clock correction can leave Android's active usage interval dated
    // ahead of the clock. Include that bucket in a live query, but never count
    // events outside the actual observation window.
    val queryEnd = if (end == now) now + 7 * UTC_DAY_MS else end
    val events = getSystemService(UsageStatsManager::class.java)
        .queryEvents(begin, queryEnd) ?: throw IOException("History unavailable")
    val usage = AppUsage(excludedPackages)
    val firstEvent = mutableMapOf<Long, Long>()
    val lastEvent = mutableMapOf<Long, Long>()
    val event = Event()
    while (events.getNextEvent(event)) {
        val t = event.timeStamp
        if (t !in begin until end) continue
        if (t in from until through) {
            val start = utcDayStart(t)
            firstEvent.putIfAbsent(start, t)
            lastEvent[start] = t
        }
        when (event.eventType) {
            Event.MOVE_TO_FOREGROUND -> usage.foreground(t, event.packageName, event.className)
            Event.MOVE_TO_BACKGROUND -> usage.background(t, event.packageName, event.className)
            Event.SCREEN_NON_INTERACTIVE -> usage.screen(t, false)
            Event.SCREEN_INTERACTIVE -> usage.screen(t, true)
            Event.KEYGUARD_SHOWN -> usage.keyguard(t, true)
            Event.KEYGUARD_HIDDEN -> usage.keyguard(t, false)
            Event.DEVICE_SHUTDOWN -> usage.foreground(t, null)
            Event.DEVICE_STARTUP -> usage.restart()
        }
    }
    if (end == now && getSystemService(PowerManager::class.java).isInteractive &&
        !getSystemService(KeyguardManager::class.java).isKeyguardLocked) {
        usage.foreground(now, null)
    }
    if (!canReadUsage()) throw SecurityException("Usage access revoked")
    return buildMap {
        for (start in from until through step UTC_DAY_MS) {
            val stop = minOf(through, start + UTC_DAY_MS)
            val sessions = usage.sessions.mapNotNull { it.clipped(start, stop) }
            if (sessions.isNotEmpty() || start in lastEvent) {
                put(start, UsageSnapshot(stop, sessions, lastEvent[start], firstEvent[start]))
            }
        }
    }
}

private const val WORK = "app-usage-history"
private val Context.history get() = UsageHistory(File(noBackupFilesDir, "app-usage-v1"))

// Serialize worker and screen operations so a late refresh cannot undo deletion. Call on IO.
internal object DeviceHistory {
    @Synchronized fun enabled(context: Context) = context.history.enabled
    @Synchronized fun hasHistory(context: Context) = context.history.hasHistory
    @Synchronized fun excludedApps(context: Context): Set<String> = ExcludedAppStore(context.noBackupFilesDir).read()

    @Synchronized fun setExcludedApps(context: Context, packages: Set<String>) {
        ExcludedAppStore(context.noBackupFilesDir).write(packages.toSet())
    }

    @Synchronized fun setEnabled(context: Context, enabled: Boolean) {
        val work = WorkManager.getInstance(context)
        if (enabled) {
            if (!context.canReadUsage()) throw SecurityException("Usage access required")
            context.history.enable()
            work.enqueueUniquePeriodicWork(WORK, ExistingPeriodicWorkPolicy.KEEP,
                PeriodicWorkRequestBuilder<UsageHistoryWorker>(6, TimeUnit.HOURS).build())
        } else {
            context.history.clear()
            work.cancelUniqueWork(WORK)
        }
    }

    @Synchronized fun refresh(context: Context) {
        if (!context.history.enabled || !context.canReadUsage()) return
        val today = LocalDate.now(ZoneOffset.UTC)
        reports(context, today.minusDays(3), today, ZoneOffset.UTC)
    }

    private fun reports(context: Context, first: LocalDate, last: LocalDate, zone: ZoneId): Map<LocalDate, UsageTotals> {
        if (!context.canReadUsage()) throw SecurityException("Usage access required")
        val now = System.currentTimeMillis()
        val builtIn = context.usageExclusions()
        val selected = excludedApps(context)
        val data = context.history.reports(first, last, zone, now, builtIn, selected) { start, stop ->
            context.liveUsage(start, stop, now, builtIn + selected)
        }
        if (!context.canReadUsage()) throw SecurityException("Usage access revoked")
        return data
    }

    @Synchronized fun totals(context: Context, day: LocalDate, zone: ZoneId = ZoneId.systemDefault()) =
        reports(context, day, day, zone).getValue(day)

    @Synchronized fun week(context: Context, day: LocalDate, zone: ZoneId = ZoneId.systemDefault()) =
        reports(context, day.minusDays(6), day, zone)

    fun sessions(context: Context, day: LocalDate, zone: ZoneId): List<AppSession> = try {
        totals(context, day, zone).sessions
    } catch (_: SecurityException) {
        emptyList()
    }
}

class UsageHistoryWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        try {
            DeviceHistory.refresh(applicationContext)
            Result.success()
        } catch (_: IOException) {
            Result.retry()
        } catch (_: SecurityException) {
            Result.success()
        }
    }
}
