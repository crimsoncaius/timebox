package com.timebox.android.ui.chronicle

import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AppUsageTest {
    private val day = LocalDate.of(2026, 11, 1)
    private val hour = 3_600_000L

    @Test fun customExclusionsEndTheCurrentSessionAndMatchExactPackageNames() {
        val usage = AppUsage(defaultUsageExclusions + "org.example.chat")
        usage.foreground(10, "maps")
        usage.foreground(20, "org.example.chat")
        usage.foreground(40, "org.example.chat.work")
        usage.background(50, "org.example.chat")
        usage.foreground(60, "com.android.settings")
        assertEquals(listOf(AppSession("maps", 10, 20), AppSession("org.example.chat.work", 40, 60)),
            usage.sessions)
    }

    @Test fun timeboxResumesEndOtherAppsWithoutCountingOurOwnForegroundTime() {
        val runtime = "com.timebox.android.issue456"
        val usage = AppUsage(defaultUsageExclusions + runtime)
        val start = day.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()
        usage.foreground(start, "maps")
        usage.foreground(start + 100, "com.timebox.android")
        usage.background(start + 110, "maps")
        usage.foreground(start + 200, "com.timebox.android.issue353")
        usage.foreground(start + 300, "com.timebox.android.issue353.dev")
        usage.foreground(start + 400, "com.timebox.android.issue353.other")
        usage.foreground(start + 500, runtime)
        usage.foreground(start + 600, "org.example.timebox")
        usage.foreground(start + 700, null)
        val report = usageForDay(day, ZoneOffset.UTC, usage.sessions, observed = true)
        assertEquals(listOf(
            AppSession("maps", start, start + 100),
            AppSession("com.timebox.android.issue353.other", start + 400, start + 500),
            AppSession("org.example.timebox", start + 600, start + 700),
        ), usage.sessions)
        assertEquals(300L, report.totalMillis)
        assertEquals(300L, report.hours[0])
        assertEquals(3, report.apps.size)
    }

    @Test fun systemNavigationEndsSessionsWithoutHidingEverydaySystemApps() {
        val excluded = defaultUsageExclusions + setOf("vendor.home", "vendor.settings")
        val usage = AppUsage(excluded)
        val start = day.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()
        val apps = listOf("com.android.camera2", "com.google.android.apps.maps", "com.google.android.apps.photos",
            "com.google.android.dialer", "com.android.settings.reader", "org.example.launcher", "org.example.systemui")
        val navigation = listOf("com.android.settings", "com.android.systemui", "com.android.launcher3",
            "com.google.android.apps.nexuslauncher", "vendor.home", "vendor.settings", "com.android.launcher")
        apps.zip(navigation).forEachIndexed { i, (app, system) ->
            val at = start + i * 60_000L
            usage.foreground(at, app)
            usage.foreground(at + 10_000, system)
            usage.background(at + 12_000, app)
        }
        usage.foreground(start + hour, null)
        val report = usageForDay(day, ZoneOffset.UTC, usage.sessions, observed = true, excludedPackages = excluded)
        assertEquals(apps, usage.sessions.map { it.packageName })
        assertEquals(apps.associateWith { 10_000L }, report.apps)
        assertEquals(70_000L, report.hours.first())
    }

    @Test fun clipsAtMidnightAndHandlesLatePauseAndScreenOff() {
        val usage = AppUsage()
        val start = day.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()
        val end = start + 24 * hour
        usage.foreground(start - hour, "A")
        usage.foreground(start + hour + 1000, "B")
        usage.background(start + hour + 2000, "A")
        usage.screen(start + hour + 4000, false)
        usage.foreground(start + 2 * hour, "Locked")
        usage.screen(end - 6000, true)
        usage.foreground(end - 5000, "A")
        usage.foreground(end + hour, null)
        val totals = usageForDay(day, ZoneOffset.UTC, usage.sessions, observed = true)
        assertEquals(mapOf("A" to hour + 6000, "B" to 3000L), totals.apps)
        assertEquals(hour, totals.hours[0])
        assertEquals(4000L, totals.hours[1])
        assertEquals(5000L, totals.hours[23])
        assertEquals(3, totals.sessions.size)
        assertEquals(AppSession("A", start, start + hour + 1000), totals.sessions.first())
        assertEquals(AppSession("A", end - 5000, end), totals.sessions.last())
        assertEquals(totals.hours.sum(), totals.sessions.sumOf { it.durationMillis })
    }

    @Test fun repeatedHourAndOpenSessionStopAtNow() {
        val zone = ZoneId.of("America/New_York")
        val start = day.atStartOfDay(zone).toInstant().toEpochMilli()
        val usage = AppUsage()
        usage.foreground(start, "A")
        usage.foreground(start + 3 * hour, null)
        val totals = usageForDay(day, zone, usage.sessions, observed = true)
        assertEquals(2 * hour, totals.hours[1])
        assertEquals(3 * hour, totals.hours.sum())
        assertEquals(1, totals.sessions.size)
    }

    @Test fun springJumpPartwayThroughAnHourSplitsTheChartAtTheTransition() {
        val zone = ZoneId.of("Pacific/Chatham")
        val day = LocalDate.of(2026, 9, 27)
        val start = day.atTime(2, 0).atZone(zone).toInstant().toEpochMilli()
        val app = AppSession("A", start, start + hour)
        val totals = usageForDay(day, zone, listOf(app), observed = true)
        assertEquals(45 * 60_000L, totals.hours[2])
        assertEquals(15 * 60_000L, totals.hours[3])
        assertEquals(listOf(app), totals.sessions)
    }

    @Test fun internalActivityChangesDoNotSplitSessionsOrCountLatePauses() {
        val usage = AppUsage()
        usage.foreground(100, "A", "List")
        usage.foreground(200, "A", "Details")
        usage.background(300, "A", "List")
        usage.background(400, "A", "Details")
        usage.foreground(410, "A", "Details")
        usage.keyguard(550, true)
        usage.foreground(600, "B")
        usage.keyguard(650, false)
        usage.foreground(700, "C")
        usage.restart()
        usage.foreground(1000, "D")
        usage.foreground(1050, null)
        assertEquals(listOf(
            AppSession("A", 100, 400), AppSession("A", 410, 550), AppSession("D", 1000, 1050),
        ), usage.sessions)
    }

    @Test fun clippedIntervalsUseExclusiveEndsAndNeverCreateSessions() {
        val session = AppSession("A", 30, 60)
        assertNull(session.clipped(0, 30))
        assertNull(session.clipped(60, 90))
        assertEquals(AppSession("A", 40, 45), session.clipped(40, 45))
        assertFalse(usageForDay(day, ZoneOffset.UTC, emptyList(), observed = false).available)
        assertTrue(usageForDay(day, ZoneOffset.UTC, emptyList(), observed = true).available)
    }
}
