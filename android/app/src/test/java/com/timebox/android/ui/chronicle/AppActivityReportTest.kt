package com.timebox.android.ui.chronicle

import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TimeBlock
import com.timebox.android.ui.day.UntrackedGap
import java.time.LocalDate
import java.time.ZoneId
import org.junit.Assert.*
import org.junit.Test

class AppActivityReportTest {
    private val date = LocalDate.of(2026, 12, 21)
    private val zone = ZoneId.of("Asia/Singapore")
    private val midnight = date.atStartOfDay(zone).toInstant().toEpochMilli()

    private fun session(app: String, start: Int, end: Int) =
        AppSession(app, midnight + start * 60_000L, midnight + end * 60_000L)

    private fun actual(id: Int, start: Int, end: Int) = TimeBlock(
        id = id, lane = Lane.Actual, taskTypeId = 1, taskTypeName = "Work", taskId = null, task = null,
        note = null, plannedBlockId = null, actualBlockId = id, startMinute = start, endMinute = end,
    )

    private val day = Day(
        date = date, blocks = listOf(actual(1, 540, 600), actual(2, 630, 660)), timezone = zone.id,
        today = date, serverNowMinute = 690, elapsedRealtime = { 0L }, capturedAtElapsedMillis = 0L,
    )

    @Test fun onlySessionsInsideUntrackedTimeOfferReview() {
        val inside = session("maps", 612, 620)
        val sessions = listOf(session("browser", 550, 600), session("chat", 603, 605), inside,
            session("chat", 630, 660), session("browser", 690, 700))
        assertEquals(mapOf(inside to listOf(UntrackedGap(600, 630))), reviewableSessions(day, sessions))
    }

    @Test fun excludedAppsDoNotAffectRankingsComparisonsOrGapSuggestions() {
        val maps = session("maps", 660, 664)
        val sessions = listOf(session("com.timebox.android", 600, 610), session("com.android.settings", 610, 629),
            maps, session("com.android.systemui", 664, 670), session("com.android.launcher3", 670, 680),
            session("com.timebox.android.issue353.dev", 680, 690))
        val usage = usageForDay(date, zone, sessions, true)
        val previous = UsageTotals(emptyList(), mapOf("maps" to 60_000L))
        val report = UsageReport(date, zone, mapOf(date to usage, date.minusDays(1) to previous),
            mapOf("maps" to AppIdentity("Maps", null)))

        assertEquals(240_000L, report.total)
        assertEquals(60_000L, report.previous)
        assertEquals(listOf("maps"), report.sortedApps(AppSort.Time))
        assertEquals("maps", dominantApp(report.usage.sessions))
        assertEquals(mapOf(maps to listOf(UntrackedGap(660, 690))), reviewableSessions(day, report.usage.sessions))
    }

    @Test fun oneLongSessionCanCoverMultipleGapsWithoutMergingThem() {
        val long = session("maps", 590, 680)
        assertEquals(listOf(UntrackedGap(660, 690), UntrackedGap(600, 630)), reviewableSessions(day, listOf(long))[long])
    }

    @Test fun suggestionsFollowOfflineTypeCreationWithoutUsingAnUnresolvedLocalId() {
        val ids = mapOf(-2 to 42)
        assertNull(resolvedAppTypeId(null, ids))
        assertNull(resolvedAppTypeId(-1, ids))
        assertEquals(42, resolvedAppTypeId(-2, ids))
        assertEquals(17, resolvedAppTypeId(17, ids))
    }

    @Test fun suggestionsRequireAStrictMajorityOfUsageAcrossSessions() {
        val equal = listOf(session("a", 1, 3), session("b", 3, 5))
        assertNull(dominantApp(emptyList()))
        assertNull(dominantApp(equal))
        assertNull(dominantApp(equal + session("c", 6, 7)))
        assertEquals("a", dominantApp(equal + session("a", 6, 7)))
    }

    @Test fun ranksByDisplayNameSessionsAndTimeWithoutInventingAMissingComparison() {
        val sessions = listOf(session("a", 10, 12), session("b", 13, 21), session("a", 22, 25), session("c", 25, 26))
        val usage = usageForDay(date, zone, sessions, true)
        val previous = usageForDay(date.minusDays(1), zone, emptyList(), false)
        val report = UsageReport(date, zone, mapOf(date to usage, date.minusDays(1) to previous),
            mapOf("a" to AppIdentity("Music", null), "b" to AppIdentity("News", null), "c" to AppIdentity("chat", null)))
        assertNull(report.previous)
        assertEquals("14m", usageDuration(report.total))
        assertEquals("0m", usageDuration(0))
        assertEquals("<1m", usageDuration(30_000))
        assertEquals(listOf("b", "a", "c"), report.sortedApps(AppSort.Time))
        assertEquals(listOf("a", "b", "c"), report.sortedApps(AppSort.Sessions))
        assertEquals(listOf("c", "a", "b"), report.sortedApps(AppSort.Name))
    }
}
