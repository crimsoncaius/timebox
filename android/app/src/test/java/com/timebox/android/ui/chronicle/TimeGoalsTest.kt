package com.timebox.android.ui.chronicle

import com.timebox.android.data.GoalBlock
import com.timebox.android.data.toModel
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.*
import java.io.IOException
import java.lang.reflect.Proxy
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.*
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class TimeGoalsTest {
    @Test fun cachedReportsDistinguishReconnectFromBackgroundRefresh() = runTest(dispatcher) {
        var disconnected = false
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            if (disconnected) return@newProxyInstance offline(args)
            when (method.name) {
                "habitsWeek" -> HabitsWeekDto("2026-09-27", "2026-09-21", "2026-09-07", emptyList())
                "timeGoals" -> week("2026-09-21")
                else -> error(method.name)
            }
        } as TimeboxApi
        val repository = TimeboxRepository(api, dispatcher)
        val habits = HabitsViewModel(repository)
        val goals = TimeGoalsViewModel(repository)
        habits.refresh(); goals.refresh(); advanceUntilIdle()
        disconnected = true
        habits.refresh(); goals.refresh()
        assertTrue(habits.state.value.backgroundRefresh)
        assertTrue(goals.state.value.backgroundRefresh)
        advanceUntilIdle()
        disconnected = false
        habits.refresh(); goals.refresh()
        assertTrue(habits.state.value.loading && habits.state.value.offline && !habits.state.value.backgroundRefresh)
        assertTrue(goals.state.value.loading && goals.state.value.offline && !goals.state.value.backgroundRefresh)
        advanceUntilIdle()
        assertFalse(habits.state.value.offline)
        assertFalse(goals.state.value.offline)
    }

    @Suppress("UNCHECKED_CAST")
    private fun offline(args: Array<Any?>?): Any {
        (args!!.last() as kotlin.coroutines.Continuation<Any?>).resumeWith(Result.failure(IOException("offline")))
        return kotlin.coroutines.intrinsics.COROUTINE_SUSPENDED
    }
    private val dispatcher = StandardTestDispatcher()
    @Before fun setup() = Dispatchers.setMain(dispatcher)
    @After fun teardown() = Dispatchers.resetMain()

    private fun goal(start: String = "2026-09-21") = TimeGoalDto(1, 2, "exercise/cardio", "week", 1,
        "2026-09-01", targetMinutes = 240, nextTargetDate = "2026-09-28",
        period = GoalPeriodDto(start, "2026-09-27", 240, 7200.0, "in_progress", emptyList()),
        days = mapOf("2026-09-23" to 7200.0))
    private fun week(start: String) = TimeGoalsWeekDto("2026-09-27", start, "2026-08-31", "Asia/Singapore",
        "2026-09-27T12:00:00Z", listOf(goal(start)))

    @Test fun `goal history bounds navigation and offline retains the confirmed report`() = runTest(dispatcher) {
        var offline = false
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            if (offline) return@newProxyInstance offline(args)
            val start = args?.get(0) as String? ?: "2026-09-21"
            when (method.name) {
                "timeGoals" -> week(start)
                else -> error(method.name)
            }
        } as TimeboxApi
        val vm = TimeGoalsViewModel(TimeboxRepository(api, dispatcher))
        vm.refresh(); advanceUntilIdle()
        vm.shiftWeek(-1); advanceUntilIdle()
        assertEquals(LocalDate.parse("2026-09-14"), vm.state.value.goals!!.weekStart)
        val confirmed = vm.state.value.goals
        offline = true
        vm.shiftWeek(-1); advanceUntilIdle()
        assertTrue(vm.state.value.offline)
        assertEquals(confirmed, vm.state.value.goals)
        assertEquals(LocalDate.parse("2026-09-14"), vm.state.value.goals!!.weekStart)
        offline = false
        vm.refresh(); advanceUntilIdle()
        assertFalse(vm.state.value.offline)
    }

    @Test fun `tabs keep independent weeks and goal failure does not block habits`() = runTest(dispatcher) {
        var failGoals = false
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            val start = args?.get(0) as String? ?: "2026-09-21"
            when (method.name) {
                "habitsWeek" -> HabitsWeekDto("2026-09-27", start, "2026-09-07", emptyList())
                "timeGoals" -> if (failGoals) offline(args) else week(start)
                else -> error(method.name)
            }
        } as TimeboxApi
        val repository = TimeboxRepository(api, dispatcher)
        val habits = HabitsViewModel(repository)
        val goals = TimeGoalsViewModel(repository)
        habits.refresh(); goals.refresh(); advanceUntilIdle()
        goals.shiftWeek(-2); habits.shiftWeek(-1); advanceUntilIdle()
        habits.refresh(); goals.refresh(); advanceUntilIdle()
        assertEquals(LocalDate.parse("2026-09-14"), habits.state.value.week!!.weekStart)
        assertEquals(LocalDate.parse("2026-09-07"), goals.state.value.goals!!.weekStart)
        failGoals = true
        goals.refresh(); habits.thisWeek(); advanceUntilIdle()
        assertTrue(goals.state.value.offline)
        assertFalse(habits.state.value.offline)
        assertNull(habits.state.value.error)
        assertEquals(LocalDate.parse("2026-09-21"), habits.state.value.week!!.weekStart)
        assertEquals(LocalDate.parse("2026-09-07"), goals.state.value.goals!!.weekStart)
    }

    @Test fun `failed save keeps the editor open and does not change a target`() = runTest(dispatcher) {
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            when (method.name) {
                "timeGoals" -> week("2026-09-21")
                "changeTimeGoalTarget" -> offline(args)
                else -> error(method.name)
            }
        } as TimeboxApi
        val vm = TimeGoalsViewModel(TimeboxRepository(api, dispatcher))
        vm.refresh(); advanceUntilIdle()
        var closed = false
        vm.saveGoal(1, false, TimeGoalWriteDto(2, "week", 1, 120)) { closed = true }
        advanceUntilIdle()
        assertFalse(closed)
        assertFalse(vm.state.value.goalSaving)
        assertNotNull(vm.state.value.goalError)
        assertEquals(240, vm.state.value.goals!!.goals.single().targetMinutes)
        vm.refresh(); advanceUntilIdle()
        assertFalse(vm.state.value.offline)
        assertNull(vm.state.value.goalError)
    }

    @Test fun `preview clips first weekly and monthly cycles without rolling the anchor`() {
        assertEquals(LocalDate.parse("2026-10-04"), firstGoalPeriodEnd(LocalDate.parse("2026-09-23"), "week", 2))
        assertEquals(LocalDate.parse("2024-02-29"), firstGoalPeriodEnd(LocalDate.parse("2024-01-31"), "month", 2))
        assertEquals(LocalDate.parse("2026-09-29"), firstGoalPeriodEnd(LocalDate.parse("2026-09-27"), "day", 3))
    }

    @Test fun `only the visible calendar week omits its dates`() {
        val monday = LocalDate.parse("2026-09-21")
        assertEquals("Every week", goal().toModel().periodLabel(monday))
        assertEquals("23 Sep 2026 – 27 Sep 2026 · Every week", goal("2026-09-23").toModel().periodLabel(monday))
        assertEquals("14 Sep 2026 – 27 Sep 2026 · Every 2 weeks",
            goal("2026-09-14").copy(interval = 2).toModel().periodLabel(monday))
    }

    @Test fun `overnight and running blocks use the reporting day and snapshot`() {
        val zone = ZoneId.of("Asia/Singapore")
        val day = LocalDate.parse("2026-09-21")
        val now = Instant.parse("2026-09-21T16:45:00Z")
        val block = GoalBlock(1, "reading", "Book", Instant.parse("2026-09-21T15:30:00Z"), null, 4500.0)
        val first = block.onDay(day, zone, now)!!
        assertEquals(1800.0, first.creditedSeconds, 0.0)
        assertEquals(Instant.parse("2026-09-21T16:00:00Z"), first.endAt)
        val second = block.onDay(day.plusDays(1), zone, now)!!
        assertNull(second.endAt)
        assertEquals(2700.0, second.creditedSeconds, 0.0)
        assertNull(block.copy(endAt = first.endAt).onDay(day.plusDays(1), zone, now))
        assertNull(block.onDay(day.minusDays(1), zone, now))
    }

    @Test fun `day clipping follows daylight saving boundaries`() {
        val zone = ZoneId.of("America/New_York")
        val end = Instant.parse("2026-03-10T00:00:00Z")
        val block = GoalBlock(1, "reading", "", Instant.parse("2026-03-07T00:00:00Z"), end, 0.0)
        assertEquals(23 * 3600.0, block.onDay(LocalDate.parse("2026-03-08"), zone, end)!!.creditedSeconds, 0.0)
    }

    @Test fun `weekly day taps reuse loaded blocks and survive refresh until the week changes`() = runTest(dispatcher) {
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            check(method.name == "timeGoals")
            week(args?.get(0) as String? ?: "2026-09-21")
        } as TimeboxApi
        val vm = TimeGoalsViewModel(TimeboxRepository(api, dispatcher))
        vm.refresh(); advanceUntilIdle()
        val date = LocalDate.parse("2026-09-23")
        vm.selectGoalDay(1, date)
        assertEquals(date, vm.state.value.selectedDays[1])
        vm.refresh(); advanceUntilIdle()
        assertEquals(date, vm.state.value.selectedDays[1])
        vm.shiftWeek(-1); advanceUntilIdle()
        assertTrue(vm.state.value.selectedDays.isEmpty())
    }

    @Test fun `refresh does not discard selected period if its request fails`() = runTest(dispatcher) {
        fun daily(date: String) = goal(date).copy(unit = "day", period = goal(date).period.copy(end = date))
        var failPeriod = false
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            when (method.name) {
                "timeGoals" -> week("2026-09-21").copy(goals = listOf(daily("2026-09-27")))
                "timeGoalPeriod" -> if (failPeriod) offline(args) else daily("2026-09-23")
                else -> error(method.name)
            }
        } as TimeboxApi
        val vm = TimeGoalsViewModel(TimeboxRepository(api, dispatcher))
        vm.refresh(); advanceUntilIdle()
        vm.selectGoalDay(1, LocalDate.parse("2026-09-23")); advanceUntilIdle()
        val selected = vm.state.value.goals
        assertEquals(LocalDate.parse("2026-09-23"), selected!!.goals.single().period.start)
        failPeriod = true
        vm.refresh(); advanceUntilIdle()
        assertEquals(selected, vm.state.value.goals)
        assertTrue(vm.state.value.offline)
        assertFalse(vm.state.value.loading)
    }

    @Test fun `successful deletion removes current row even when refresh fails`() = runTest(dispatcher) {
        var saved = false
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            when (method.name) {
                "timeGoals" -> if (saved) offline(args) else week("2026-09-21")
                "deleteTimeGoal" -> { saved = true; Unit }
                else -> error(method.name)
            }
        } as TimeboxApi
        val vm = TimeGoalsViewModel(TimeboxRepository(api, dispatcher))
        vm.refresh(); advanceUntilIdle()
        var closed = false
        vm.deleteGoal(1) { closed = true }; advanceUntilIdle()
        assertTrue(closed)
        assertTrue(vm.state.value.goals!!.goals.isEmpty())
        assertTrue(vm.state.value.offline)
    }

}
