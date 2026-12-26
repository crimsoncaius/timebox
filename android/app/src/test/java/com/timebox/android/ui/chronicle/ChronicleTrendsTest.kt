package com.timebox.android.ui.chronicle

import com.timebox.android.data.ArchivedDay
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.ChronicleDayDto
import com.timebox.android.data.remote.ChronicleMonthDto
import com.timebox.android.data.remote.TimeboxApi
import com.timebox.android.data.remote.TrendsDto
import java.lang.reflect.Proxy
import java.time.LocalDate
import kotlin.coroutines.Continuation
import kotlin.coroutines.intrinsics.COROUTINE_SUSPENDED
import kotlin.coroutines.resume
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.*
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class ChronicleTrendsTest {
    @Test fun `empty headings use calendar periods across a year boundary`() {
        val today = LocalDate.parse("2027-01-01")
        fun heading(period: String, start: String) = emptyTrendHeading(period, LocalDate.parse(start), today)
        assertEquals("No time recorded today", heading("day", "2027-01-01"))
        assertEquals("No time recorded yesterday", heading("day", "2026-12-31"))
        assertEquals("No time recorded this week", heading("week", "2026-12-28"))
        assertEquals("No time recorded last week", heading("week", "2026-12-21"))
        assertEquals("No time recorded in the selected week", heading("week", "2026-12-14"))
        assertEquals("No time recorded this month", heading("month", "2027-01-01"))
        assertEquals("No time recorded last month", heading("month", "2026-12-01"))
        assertEquals("No time recorded in this range", heading("custom", "2026-12-21"))
    }

    private val dispatcher = StandardTestDispatcher()
    @Before fun before() = Dispatchers.setMain(dispatcher)
    @After fun after() = Dispatchers.resetMain()

    @Test fun `calendar keeps loaded and empty months during refresh and clears on navigation`() = runTest(dispatcher) {
        val date = LocalDate.parse("2026-10-02")
        var fail = false
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            check(method.name == "chronicleMonth")
            if (fail) throw java.io.IOException("Offline")
            val month = args!![0] as String? ?: "2026-10"
            val rows = if (month == "2026-10") listOf(ChronicleDayDto(date.toString(), 1, 0, false)) else emptyList()
            ChronicleMonthDto(month, date.toString(), rows)
        } as TimeboxApi
        val vm = ChronicleViewModel(TimeboxRepository(api, dispatcher))
        vm.open()
        assertTrue(vm.state.value.loading)
        advanceUntilIdle()
        fail = true
        vm.open(date)
        assertFalse(vm.state.value.loading)
        assertTrue(date in vm.state.value.archived)
        advanceUntilIdle()
        assertNotNull(vm.state.value.error)
        fail = false
        vm.load()
        assertTrue(vm.state.value.loading)
        assertTrue(date in vm.state.value.archived)
        advanceUntilIdle()
        vm.shiftMonth(-1)
        assertTrue(vm.state.value.loading)
        assertTrue(vm.state.value.archived.isEmpty())
        advanceUntilIdle()
        vm.load()
        assertFalse(vm.state.value.loading)
        advanceUntilIdle()
        vm.goToThisMonth()
        assertTrue(vm.state.value.loading)
        advanceUntilIdle()
        assertTrue(date in vm.state.value.archived)
    }

    @Test fun `uses report dates for navigation and preserves Trends while drilling across months`() = runTest(dispatcher) {
        val calls = mutableListOf<List<Any?>>()
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            check(method.name == "trends")
            calls += args!!.take(4)
            TrendsDto("2026-09-28", "2026-10-04", "2026-10-02", "Asia/Singapore", "2026-10-02T00:00:00Z", 0.0, emptyList())
        } as TimeboxApi
        val vm = ChronicleViewModel(TimeboxRepository(api, dispatcher))
        vm.selectView(ChronicleView.Trends)
        advanceUntilIdle()
        assertEquals(listOf("week", null, null, null), calls.last())
        assertFalse(canAdvanceTrendRange(vm.state.value.trends!!, "week"))
        vm.shiftRange(1)
        advanceUntilIdle()
        assertEquals(1, calls.size)
        vm.loadTrends()
        assertFalse(vm.state.value.trendsLoading)
        assertNotNull(vm.state.value.trends)
        advanceUntilIdle()
        vm.shiftRange(-1)
        assertTrue(vm.state.value.trendsLoading)
        assertNull(vm.state.value.trends)
        advanceUntilIdle()
        assertEquals("2026-09-21", calls.last()[1])
        vm.showContributingDays("work", mapOf("2026-09-30" to 600.0, "2026-10-01" to 900.0))
        assertEquals(LocalDate.of(2026, 10, 1), vm.state.value.monthStart)
        assertEquals(2, vm.state.value.highlightedDays.size)
        assertEquals("week", vm.state.value.period)
        assertEquals(LocalDate.of(2026, 9, 21), vm.state.value.anchor)
        assertEquals(TrendHighlightRange("week", LocalDate.of(2026, 9, 28), LocalDate.of(2026, 10, 4)), vm.state.value.highlightedRange)
        vm.clearHighlights()
        assertTrue(vm.state.value.highlightedDays.isEmpty())
        assertNull(vm.state.value.highlightedRange)
    }

    @Test fun `range heading is readable and adds the year only outside the current one`() {
        val today = LocalDate.of(2026, 9, 27)
        assertEquals("Sun 27 Sep", trendRangeHeading("day", today, today, today))
        assertEquals("21–27 Sep", trendRangeHeading("week", LocalDate.of(2026, 9, 21), today, today))
        assertEquals("28 Sep – 4 Oct", trendRangeHeading("week", LocalDate.of(2026, 9, 28), LocalDate.of(2026, 10, 4), today))
        assertEquals("September 2026", trendRangeHeading("month", LocalDate.of(2026, 9, 1), LocalDate.of(2026, 9, 30), today))
        assertEquals("15–21 Sep 2025", trendRangeHeading("week", LocalDate.of(2025, 9, 15), LocalDate.of(2025, 9, 21), today))
        assertEquals("29 Dec – 4 Jan", trendRangeHeading("week", LocalDate.of(2025, 12, 29), LocalDate.of(2026, 1, 4), today))
        assertEquals("24 Aug – 6 Sep", trendRangeHeading("custom", LocalDate.of(2026, 8, 24), LocalDate.of(2026, 9, 6), today))
        assertEquals("14 Sep 2025 – 6 Sep 2026", trendRangeHeading("custom", LocalDate.of(2025, 9, 14), LocalDate.of(2026, 9, 6), today))
    }

    @Test fun `custom days are picked first day then last, restarting when an earlier day is tapped`() {
        val draft = RangeDraft(LocalDate.of(2026, 9, 14), LocalDate.of(2026, 9, 20))
        val started = nextRangeDraft(draft, LocalDate.of(2026, 9, 16))
        assertEquals(RangeDraft(LocalDate.of(2026, 9, 16), null), started)
        assertEquals(RangeDraft(LocalDate.of(2026, 9, 16), LocalDate.of(2026, 9, 18)), nextRangeDraft(started, LocalDate.of(2026, 9, 18)))
        assertEquals(RangeDraft(LocalDate.of(2026, 9, 16), LocalDate.of(2026, 9, 16)), nextRangeDraft(started, LocalDate.of(2026, 9, 16)))
        assertEquals(RangeDraft(LocalDate.of(2026, 9, 2), null), nextRangeDraft(started, LocalDate.of(2026, 9, 2)))
        assertEquals("1 day", dayCountLabel(LocalDate.of(2026, 9, 16), LocalDate.of(2026, 9, 16)))
        assertEquals("14 days", dayCountLabel(LocalDate.of(2026, 8, 24), LocalDate.of(2026, 9, 6)))
    }

    @Test fun `range calendar lays a month out in Monday-first weeks`() {
        val september = rangeMonthCells(java.time.YearMonth.of(2026, 9))
        assertEquals(35, september.size)
        assertNull(september[0])
        assertEquals(LocalDate.of(2026, 9, 1), september[1])
        assertEquals(LocalDate.of(2026, 9, 30), september[30])
        assertTrue(september.drop(31).all { it == null })
        val june = rangeMonthCells(java.time.YearMonth.of(2026, 6))
        assertEquals(LocalDate.of(2026, 6, 1), june[0])
        assertEquals(35, june.size)
    }

    @Test fun `current range control is decided from the anchor so switching periods never flashes`() {
        val today = LocalDate.of(2026, 9, 27)
        fun current(period: String, anchor: LocalDate?) = showsCurrentTrendRange(ChronicleUiState(period = period, anchor = anchor, today = today))
        assertTrue(current("week", null))
        assertTrue(current("week", LocalDate.of(2026, 9, 21)))
        assertFalse(current("week", LocalDate.of(2026, 9, 20)))
        assertTrue(current("month", LocalDate.of(2026, 9, 1)))
        assertFalse(current("month", LocalDate.of(2026, 8, 31)))
        assertFalse(current("day", LocalDate.of(2026, 9, 26)))
        assertTrue(current("day", today))
    }

    @Test fun `highlight summary counts contributing days against the drilled range`() {
        val week = TrendHighlightRange("week", LocalDate.of(2026, 9, 21), LocalDate.of(2026, 9, 27))
        assertEquals("Week · 21–27 Sep 2026", chronicleHighlightRangeLabel(week))
        assertEquals("Month · September 2026", chronicleHighlightRangeLabel(TrendHighlightRange("month", LocalDate.of(2026, 9, 1), LocalDate.of(2026, 9, 30))))
        assertEquals("Custom range · 28 Sep – 4 Oct 2026", chronicleHighlightRangeLabel(TrendHighlightRange("custom", LocalDate.of(2026, 9, 28), LocalDate.of(2026, 10, 4))))
        assertEquals(" on 1 of 7 days, 2h 5m in total.", chronicleHighlightSummary(mapOf("2026-09-26" to 7500.0), week))
        assertEquals(" on 2 days, 0h 30m in total.", chronicleHighlightSummary(mapOf("2026-09-22" to 600.0, "2026-09-23" to 1200.0), null))
    }

    @Test fun `calendar calls a day empty only in the loaded month`() {
        val recorded = LocalDate.of(2026, 8, 1)
        val august = ChronicleUiState(
            monthStart = recorded, today = LocalDate.of(2026, 8, 25), loading = false, hasCalendar = true,
            archived = mapOf(recorded to ArchivedDay(recorded, plannedCount = 0, actualCount = 1, hasCompletion = false)),
        )
        val highlighted = august.copy(highlightedDays = mapOf("2026-07-31" to 2400.0, "2026-08-01" to 1800.0))
        assertEquals("2026-07-31, time recorded", chronicleDayDescription(highlighted, LocalDate.of(2026, 7, 31)))
        assertEquals("2026-07-30, recorded time not loaded", chronicleDayDescription(highlighted, LocalDate.of(2026, 7, 30)))
        assertEquals("2026-07-31, recorded time not loaded", chronicleDayDescription(august, LocalDate.of(2026, 7, 31)))
        assertEquals("2026-08-01, time recorded", chronicleDayDescription(august, recorded))
        assertEquals("2026-08-02, no time recorded", chronicleDayDescription(august, LocalDate.of(2026, 8, 2)))
        assertEquals("2026-08-25, today, no time recorded", chronicleDayDescription(august, august.today))
        // A failed or pending read says nothing about the displayed month either.
        val unread = highlighted.copy(archived = emptyMap(), hasCalendar = false)
        assertEquals("2026-08-02, recorded time not loaded", chronicleDayDescription(unread, LocalDate.of(2026, 8, 2)))
    }

    @Test fun `custom range stops at server Today and rejects future dates before requesting`() = runTest(dispatcher) {
        val calls = mutableListOf<List<Any?>>()
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            check(method.name == "trends")
            calls += args!!.take(4)
            TrendsDto("2026-09-28", "2026-10-04", "2026-10-02", "Asia/Singapore", "2026-10-02T00:00:00Z", 0.0, emptyList())
        } as TimeboxApi
        val vm = ChronicleViewModel(TimeboxRepository(api, dispatcher))
        vm.selectView(ChronicleView.Trends)
        advanceUntilIdle()
        vm.setPeriod("custom")
        advanceUntilIdle()
        assertEquals(LocalDate.of(2026, 10, 2), vm.state.value.customEnd)
        assertEquals("2026-10-02", calls.last()[3])
        val callCount = calls.size
        vm.customRange(LocalDate.of(2026, 9, 28), LocalDate.of(2026, 10, 3))
        advanceUntilIdle()
        assertEquals(callCount, calls.size)
        assertTrue(vm.state.value.customRangeError!!.contains("Today"))
        vm.customRange(LocalDate.of(2026, 9, 28), LocalDate.of(2026, 10, 2))
        advanceUntilIdle()
        assertEquals(callCount + 1, calls.size)
        assertNull(vm.state.value.customRangeError)
    }

    @Test fun `older refresh cannot replace a newer report and unchanged custom days reload`() = runTest(dispatcher) {
        val requests = mutableListOf<Continuation<TrendsDto>>()
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            check(method.name == "trends")
            @Suppress("UNCHECKED_CAST")
            val request = args!!.last() as Continuation<TrendsDto>
            requests += request
            COROUTINE_SUSPENDED
        } as TimeboxApi
        fun report(seconds: Double) = TrendsDto("2026-10-01", "2026-10-02", "2026-10-02", "Asia/Singapore", "2026-10-02T00:00:00Z", seconds, emptyList())
        val vm = ChronicleViewModel(TimeboxRepository(api, dispatcher))
        vm.setToday(LocalDate.of(2026, 10, 2))
        vm.openRange(LocalDate.of(2026, 10, 1), LocalDate.of(2026, 10, 2))
        advanceUntilIdle()
        vm.loadTrends()
        advanceUntilIdle()
        assertEquals(2, requests.size)
        requests[1].resume(report(5400.0))
        advanceUntilIdle()
        requests[0].resume(report(0.0))
        advanceUntilIdle()
        assertEquals(5400.0, vm.state.value.trends!!.durationSeconds, 0.0)
        assertFalse(vm.state.value.trendsLoading)

        vm.customRange(LocalDate.of(2026, 10, 1), LocalDate.of(2026, 10, 2))
        advanceUntilIdle()
        assertEquals(3, requests.size)
        requests[2].resume(report(2700.0))
        advanceUntilIdle()
        assertEquals(2700.0, vm.state.value.trends!!.durationSeconds, 0.0)
    }

    @Test fun `contributing days refresh a month Calendar already loaded`() = runTest(dispatcher) {
        val date = LocalDate.of(2026, 10, 1)
        var actual = 0
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, _ ->
            check(method.name == "chronicleMonth")
            ChronicleMonthDto("2026-10", "2026-10-02", listOf(ChronicleDayDto(date.toString(), 1, actual, false)))
        } as TimeboxApi
        val vm = ChronicleViewModel(TimeboxRepository(api, dispatcher))
        vm.open(date)
        advanceUntilIdle()
        assertEquals(0, vm.state.value.archived.getValue(date).actualCount)
        actual = 1
        vm.showContributingDays("work", mapOf(date.toString() to 1800.0))
        advanceUntilIdle()
        assertEquals(1, vm.state.value.archived.getValue(date).actualCount)
    }

    @Test fun `choosing days stops a saved range at Today`() {
        val today = LocalDate.of(2026, 12, 25)
        val tomorrow = today.plusDays(1)
        val start = LocalDate.of(2026, 12, 23)
        assertEquals(RangeDraft(start, today), rangeThroughToday(start, tomorrow, today))
        assertEquals(RangeDraft(today, today), rangeThroughToday(tomorrow, tomorrow, today))
        assertEquals(RangeDraft(start, start), rangeThroughToday(start, start, today))
    }

    @Test fun `subminute recorded time does not look empty`() {
        assertEquals("<1m", trendDuration(40.0))
        assertEquals("1h 1m", trendDuration(3660.0))
    }
}
