package com.timebox.android.ui.chronicle

import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.File
import java.io.IOException
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class UsageHistoryTest {
    @get:Rule val temp = TemporaryFolder()
    private val today = LocalDate.of(2026, 12, 25)
    private val start = today.toEpochDay() * UTC_DAY_MS
    private val directory get() = File(temp.root, "history")
    private fun history() = UsageHistory(directory)
    private fun capture(from: Long, to: Long, through: Long = to) =
        UsageSnapshot(through, listOf(AppSession("app", from, to)), to)

    @Test fun exclusionsAreDevicePreferencesIndependentOfArchiveConsentAndDeletion() {
        fun preferences() = ExcludedAppStore(temp.root)
        assertEquals(emptySet<String>(), preferences().read())
        val selected = setOf("chat", "maps")
        preferences().write(selected)
        assertFalse(history().hasHistory)
        assertEquals(selected, preferences().read())
        history().enable()
        history().clear()
        assertEquals(selected, preferences().read())
        preferences().write(setOf("music"))
        assertEquals(setOf("music"), preferences().read())
        assertThrows(IOException::class.java) { preferences().write(setOf("invalid\nname")) }
        assertEquals(setOf("music"), preferences().read())
        preferences().write(emptySet())
        assertTrue(preferences().read().isEmpty())
    }

    @Test fun concurrentPreferenceReadsSeeOnlyWholeSelections() {
        val selections = listOf(setOf("maps", "news"), setOf("chat", "work", "video"))
        val store = ExcludedAppStore(temp.root)
        store.write(selections.first())
        val pool = java.util.concurrent.Executors.newFixedThreadPool(3)
        try {
            val writers = selections.map { packages -> pool.submit { repeat(10) { store.write(packages) } } }
            val reader = pool.submit { repeat(20) { assertTrue(store.read() in selections) } }
            (writers + reader).forEach { it.get() }
            assertTrue(store.read() in selections)
        } finally {
            pool.shutdownNow()
        }
    }

    @Test fun excludingAnAppHidesExistingSessionsAndPreventsNewOnesWithoutErasingHistory() {
        val saved = AppSession("chat", start + 100, start + 200)
        val first = AppSession("maps", start, start + 100)
        val later = AppSession("maps", start + 200, start + 900)
        val end = start + UTC_DAY_MS
        history().enable()
        history().reports(today, today, ZoneOffset.UTC, start + 200) { _, through ->
            mapOf(start to UsageSnapshot(through, listOf(first, saved), start + 150))
        }
        val hidden = setOf("chat")
        val filtered = history().reports(today, today, ZoneOffset.UTC, end, selectedExclusions = hidden) { _, _ ->
            val newer = AppSession("chat", start + 900, start + 1000)
            val system = AppSession("com.android.settings", start + 1000, start + 1100)
            mapOf(start to UsageSnapshot(end, listOf(first, saved, later, newer, system), start + 1050))
        }.getValue(today)
        assertEquals(listOf(first, later), filtered.sessions)
        assertEquals(mapOf("maps" to 800L), filtered.apps)
        assertEquals(800L, filtered.hours.sum())
        fun archived(exclusions: Set<String>) = history().reports(today, today, ZoneOffset.UTC, end,
            selectedExclusions = exclusions) { _, _ -> error("Already archived") }.getValue(today)
        assertEquals(filtered, archived(hidden))
        val restored = archived(emptySet())
        assertEquals(listOf(first, saved, later), restored.sessions)
        assertEquals(mapOf("chat" to 100L, "maps" to 800L), restored.apps)
        assertEquals(900L, restored.hours.sum())
    }

    @Test fun customExclusionsHideLegacySummariesReversiblyAndKeepMissingDatesUnknown() {
        directory.mkdir()
        File(directory, "enabled").createNewFile()
        DataOutputStream(File(directory, today.toString()).outputStream()).use { out ->
            repeat(24) { out.writeLong(if (it == 13) 700 else 0) }
            out.writeInt(2)
            out.writeUTF("maps")
            out.writeLong(200)
            out.writeUTF("chat")
            out.writeLong(500)
        }
        fun week(packages: Set<String>) = history().reports(today.minusDays(6), today, ZoneOffset.UTC,
            start + UTC_DAY_MS, selectedExclusions = packages) { _, _ -> emptyMap() }
        val hidden = week(setOf("chat"))
        assertEquals(mapOf("maps" to 200L), hidden.getValue(today).apps)
        assertTrue(hidden.getValue(today).hours.isEmpty())
        assertFalse(hidden.getValue(today.minusDays(1)).available)
        val zero = week(setOf("maps", "chat")).getValue(today)
        assertTrue(zero.available)
        assertEquals(0L, zero.totalMillis)
        val restored = week(emptySet()).getValue(today)
        assertEquals(700L, restored.hours[13])
        assertEquals(700L, restored.totalMillis)
    }

    @Test fun completedOldSessionsAreRewrittenWithoutTimeboxOrSystemNavigation() {
        val runtime = "org.test.custom"
        val storage = history()
        val excluded = defaultUsageExclusions + setOf(runtime, "vendor.home")
        storage.enable()
        val other = AppSession("com.timebox.android.other", start + 150, start + 250)
        val file = File(directory, "${today.toEpochDay()}.sessions")
        DataOutputStream(file.outputStream()).use { out ->
            out.writeLong(start + UTC_DAY_MS)
            out.writeLong(start + 700)
            val sessions = listOf(AppSession(runtime, start, start + 150), other,
                AppSession("com.timebox.android.issue353.dev", start + 250, start + 350),
                AppSession("com.android.settings", start + 350, start + 400),
                AppSession("com.android.systemui", start + 400, start + 450),
                AppSession("vendor.home", start + 450, start + 700))
            out.writeInt(sessions.size)
            for (session in sessions) {
                out.writeUTF(session.packageName)
                out.writeLong(session.startMillis)
                out.writeLong(session.endMillis)
            }
        }
        val report = storage.reports(today, today, ZoneOffset.UTC, start + UTC_DAY_MS, excluded) { _, _ ->
            error("A completed archive should not need live events")
        }.getValue(today)
        assertEquals(listOf(other), report.sessions)
        assertEquals(100L, report.totalMillis)
        assertEquals(100L, report.hours.sum())
        DataInputStream(file.inputStream()).use { input ->
            input.readLong() // coverage
            input.readLong() // last event
            assertEquals(1, input.readInt())
            assertEquals(other.packageName, input.readUTF())
        }
    }

    @Test fun newHistorySkipsNavigationEvenWhenTheLauncherChangesLater() {
        val storage = history()
        storage.enable()
        val clock = AppSession("com.google.android.deskclock", start, start + 60_000)
        val phone = AppSession("com.google.android.dialer", start + 180_000, start + 240_000)
        val sessions = listOf(clock, AppSession("vendor.home", start + 60_000, start + 120_000),
            AppSession("com.android.settings", start + 120_000, start + 180_000), phone)
        val now = start + UTC_DAY_MS
        val report = storage.reports(today, today, ZoneOffset.UTC, now, defaultUsageExclusions + "vendor.home") { _, _ ->
            mapOf(start to UsageSnapshot(now, sessions, phone.endMillis))
        }.getValue(today)
        assertEquals(listOf(clock, phone), report.sessions)
        assertEquals(120_000L, report.totalMillis)
        val reloaded = history().reports(today, today, ZoneOffset.UTC, now) { _, _ ->
            error("A completed archive should not need live events")
        }
        assertEquals(report, reloaded.getValue(today))
    }

    @Test fun ownActivityPreservesKnownZeroAcrossReportingMidnightWithoutSavingSessionTimes() {
        val zone = ZoneId.of("Asia/Singapore")
        val runtime = "org.test.custom"
        val storage = history()
        val excluded = defaultUsageExclusions + runtime
        storage.enable()
        val opened = start + 16 * 3_600_000L - 15_000L
        val closed = opened + 30_000L
        val report = storage.reports(today, today.plusDays(1), zone, start + 2 * UTC_DAY_MS, excluded) { _, _ ->
            mapOf(start to UsageSnapshot(start + UTC_DAY_MS, listOf(AppSession(runtime, opened, closed)), closed))
        }
        report.values.forEach {
            assertTrue(it.available)
            assertEquals(0L, it.totalMillis)
            assertEquals(0L, it.hours.sum())
            assertTrue(it.apps.isEmpty())
            assertTrue(it.sessions.isEmpty())
        }
        val file = File(directory, "${today.toEpochDay()}.sessions")
        DataInputStream(file.inputStream()).use { input ->
            assertEquals(start + UTC_DAY_MS, input.readLong())
            assertNotEquals(closed, input.readLong())
            assertEquals(0, input.readInt())
            assertNotEquals(opened, input.readLong())
        }
        val restored = storage.reports(today, today.plusDays(1), zone, start + 2 * UTC_DAY_MS, excluded) { _, _ -> emptyMap() }
        assertEquals(report, restored)
    }

    @Test fun oldMixedSummariesKeepOtherDailyTotalsWithoutGuessingAtHourlyBreakdowns() {
        directory.mkdir()
        File(directory, "enabled").createNewFile()
        val runtime = "org.test.custom"
        fun summary(day: LocalDate, entries: Map<String, Long>) {
            DataOutputStream(File(directory, day.toString()).outputStream()).use { out ->
                repeat(24) { out.writeLong(if (it == 12) entries.values.sum() else 0) }
                out.writeInt(entries.size)
                entries.forEach { (name, ms) -> out.writeUTF(name); out.writeLong(ms) }
            }
        }
        summary(today.minusDays(1), mapOf(runtime to 230L, "com.timebox.android" to 300L, "com.android.systemui" to 40L))
        summary(today, mapOf("maps" to 120L, "com.android.settings" to 300L, "vendor.home" to 50L))
        val week = history().reports(today.minusDays(6), today, ZoneOffset.UTC,
            start + UTC_DAY_MS, defaultUsageExclusions + setOf(runtime, "vendor.home")) { _, _ -> emptyMap() }
        val daily = week.getValue(today)
        assertEquals(mapOf("maps" to 120L), daily.apps)
        assertEquals(120L, daily.totalMillis)
        assertTrue(daily.hours.isEmpty())
        assertTrue(daily.sessions.isEmpty())
        val previous = week.getValue(today.minusDays(1))
        assertTrue(previous.available)
        assertEquals(0L, previous.totalMillis)
        assertTrue(previous.apps.isEmpty())
        assertFalse(week.getValue(today.minusDays(2)).available)
    }

    @Test fun optInAndDeletionSurviveRestartAndPendingWork() {
        fun refresh() = history().reports(today, today, ZoneOffset.UTC, start + 500) { from, to ->
            mapOf(from to capture(from, to))
        }
        assertEquals(500L, refresh().getValue(today).hours.sum())
        assertFalse(directory.exists())
        history().enable()
        refresh()
        assertTrue(history().enabled)
        assertTrue(history().hasHistory)
        assertEquals(listOf(AppSession("app", start, start + 500)),
            history().reports(today, today, ZoneOffset.UTC, start + 500) { _, _ ->
                error("Already captured")
            }.getValue(today).sessions)
        history().clear()
        refresh()
        assertFalse(history().enabled)
        assertFalse(history().hasHistory)
        assertTrue(temp.root.listFiles()!!.isEmpty())
    }

    @Test fun refreshReplacesOverlappingSnapshotsAndNeverErasesAnExpiredPrefix() {
        history().enable()
        fun refresh(now: Long, fresh: UsageSnapshot?) =
            history().reports(today, today, ZoneOffset.UTC, now) { _, _ ->
                if (fresh != null) mapOf(start to fresh) else emptyMap()
            }.getValue(today)
        refresh(start + 500, capture(start, start + 500))
        assertEquals(600L, refresh(start + 600, capture(start, start + 600)).hours.sum())
        val later = refresh(start + 800, capture(start + 550, start + 800))
        assertEquals(listOf(AppSession("app", start, start + 800)), later.sessions)
        assertEquals(later, refresh(start + 2 * UTC_DAY_MS, null))
        refresh(start + UTC_DAY_MS, capture(start + 4000, start + 5000, start + UTC_DAY_MS))
        val summary = history().reports(today, today, ZoneOffset.UTC, start + 365 * UTC_DAY_MS) { _, _ ->
            error("A full day should come from disk")
        }.getValue(today)
        assertEquals(1800L, summary.hours.sum())
        assertEquals(2, summary.sessions.size)
    }

    @Test fun legacySummaryDoesNotEnableSessionStorageOrInventSessions() {
        directory.mkdir()
        File(directory, "enabled").createNewFile()
        DataOutputStream(File(directory, today.toString()).outputStream()).use { output ->
            repeat(24) { output.writeLong(if (it == 8) 500L else 0L) }
            output.writeInt(1)
            output.writeUTF("example")
            output.writeLong(500)
        }
        assertTrue(history().hasHistory)
        assertFalse(history().enabled)
        val report = history().reports(today, today, ZoneOffset.UTC, start + 1000) { from, to ->
            mapOf(from to capture(from, from + 100, to))
        }.getValue(today)
        assertEquals(mapOf("example" to 500L), report.apps)
        assertEquals(500L, report.hours[8])
        assertTrue(report.sessions.isEmpty())
        assertEquals(2, directory.listFiles()!!.size)
        history().clear()
        assertFalse(history().hasHistory)
    }

    @Test fun anUnavailableBufferDoesNotHideSavedSessionsButRevocationIsNeverIgnored() {
        history().enable()
        val now = start + UTC_DAY_MS
        history().reports(today, today, ZoneOffset.UTC, now) { from, through ->
            mapOf(from to capture(start, start + 500, through))
        }
        val report = history().reports(today.minusDays(6), today, ZoneOffset.UTC, now) { _, _ ->
            throw IOException("Buffer unavailable")
        }
        assertEquals(500L, report.getValue(today).hours.sum())
        assertFalse(report.getValue(today.minusDays(2)).available)
        assertThrows(SecurityException::class.java) {
            history().reports(today.minusDays(6), today, ZoneOffset.UTC, now) { _, _ ->
                throw SecurityException("Access revoked")
            }
        }
    }

    @Test fun weekIsQueriedOnceAndCanBeReprojectedAcrossMidnightAfterTravel() {
        val hour = 3_600_000L
        val zone = ZoneId.of("Asia/Singapore")
        val now = start + 3 * UTC_DAY_MS
        history().enable()
        var queries = 0
        val week = history().reports(today.minusDays(6), today, zone, now) { from, through ->
            queries++
            assertEquals(start - 7 * UTC_DAY_MS, from)
            assertEquals(start + UTC_DAY_MS, through)
            mapOf(
                start - UTC_DAY_MS to UsageSnapshot(start, listOf(
                    AppSession("A", start - 9 * hour, start - 7 * hour),
                    AppSession("B", start - hour, start),
                ), start - hour),
                start to UsageSnapshot(start + UTC_DAY_MS, listOf(
                    AppSession("B", start, start + hour),
                    AppSession("C", start + 15 * hour, start + 17 * hour),
                ), start + 17 * hour),
            )
        }
        assertEquals(1, queries)
        assertEquals(7, week.size)
        assertFalse(week.getValue(today.minusDays(3)).available)
        assertEquals(mapOf("A" to hour), week.getValue(today.minusDays(1)).apps)
        val day = week.getValue(today)
        assertEquals(mapOf("A" to hour, "B" to 2 * hour, "C" to hour), day.apps)
        assertEquals(3, day.sessions.size)
        assertEquals(AppSession("B", start - hour, start + hour), day.sessions[1])
        val utc = history().reports(today, today, ZoneOffset.UTC, now) { _, _ ->
            error("Changed zone should reuse archived days")
        }.getValue(today)
        assertEquals(mapOf("B" to hour, "C" to 2 * hour), utc.apps)
    }
}
