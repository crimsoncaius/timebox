package com.timebox.android.ui.assistant

import com.timebox.android.data.ArchivedDay
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TimeBlock
import com.timebox.android.data.GoalPeriod
import com.timebox.android.data.RecurrenceFrequency
import com.timebox.android.data.RecurrenceMode
import com.timebox.android.data.RecurrenceStatus
import com.timebox.android.data.RecurringTemplate
import com.timebox.android.data.TaskStatus
import com.timebox.android.data.TaskType
import com.timebox.android.data.TimeGoal
import com.timebox.android.data.TimeGoalsWeek
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.ChronicleMonthDto
import com.timebox.android.data.remote.TimeboxApi
import com.timebox.android.data.remote.TrendNodeDto
import com.timebox.android.data.remote.TrendsDto
import com.timebox.android.ui.AppRoutes
import com.timebox.android.ui.assistant.AssistantScreenContext.Row
import com.timebox.android.ui.battleplan.BattlePlanScope
import com.timebox.android.ui.battleplan.BattlePlanUiState
import com.timebox.android.ui.battleplan.RecurringUiState
import com.timebox.android.ui.battleplan.task
import com.timebox.android.ui.chronicle.ChronicleUiState
import com.timebox.android.ui.chronicle.ChronicleView
import com.timebox.android.ui.chronicle.ChronicleViewModel
import com.timebox.android.ui.chronicle.TimeGoalsUiState
import com.timebox.android.ui.chronicle.trendSelection
import com.timebox.android.ui.day.DayPageState
import com.timebox.android.ui.day.DayUiState
import com.timebox.android.ui.planning.PlanningSessionState
import com.timebox.android.ui.planningAppliedSince
import com.timebox.android.ui.types.TypeGroup
import com.timebox.android.ui.types.TypesUiState
import java.lang.reflect.Proxy
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.*
import org.junit.Test

class AmbientPageTest {
    @Test fun daySelectionUsesSavedLaneIdentityWithoutSendingDraftsOrStaleIds() {
        val date = LocalDate.of(2026, 12, 12)
        val plan = TimeBlock(7, Lane.Planned, 2, "Reading", null, null, null, null,
            startMinute = 780, endMinute = 810)
        val actual = plan.copy(id = -3, lane = Lane.Actual, actualBlockId = 7)
        val day = Day(date, listOf(plan, actual, plan.copy(id = -4)), timezone = "Asia/Singapore",
            today = date, serverNowMinute = 900, elapsedRealtime = { 0L })
        val state = DayUiState(date = date, pages = mapOf(date to DayPageState(day)),
            planning = PlanningSessionState(selectedTaskId = 7))
        fun selected(id: Int) = state.copy(selected = com.timebox.android.ui.day.BlockRef(date, id)).assistantContext().selected_ids
        assertEquals(listOf("7", "planned_block:7"), selected(7))
        assertEquals(listOf("7", "actual_block:7"), selected(-3))
        assertEquals(listOf("7"), selected(-4))
        assertEquals(listOf("7"), selected(99))
    }

    private val monday = LocalDate.parse("2026-09-21")
    private val report = TrendsDto("2026-09-21", "2026-09-27", "2026-10-02", "UTC", "2026-10-02T12:00:00Z",
        60.0, listOf(TrendNodeDto("work", "Work", 60.0, 60.0, emptyMap(), emptyMap())))

    @Test fun `each specialist maps to its own route and Conversation stays Internal`() {
        val routes = mapOf(
            "day" to AppRoutes.DayPattern, "habits" to AppRoutes.Habits, "battle_plan" to AppRoutes.BattlePlan,
            "chronicle" to AppRoutes.Chronicle, "trends" to AppRoutes.Trends, "recurring" to AppRoutes.Recurring,
            "goals" to AppRoutes.TimeGoals, "task_types" to AppRoutes.Types, "settings" to AppRoutes.Settings,
            "change_history" to AppRoutes.Review, "quick" to "quick",
        )
        assertEquals(routes, AssistantPage.entries.filter { it.supportsAmbient }.associate { it.name to it.route })
        assertEquals(AppRoutes.Assistant, AssistantPage.assistant.route)
        routes.forEach { (name, route) -> assertEquals(route, navigation(name)?.page?.route) }
        assertNull(navigation("unknown"))
    }

    private fun navigation(page: String, date: String = "2026-09-23") =
        AssistantNavigation.parse(Json.parseToJsonElement("""{"page":"$page","date":"$date"}""").jsonObject)

    @Test fun `dated navigation respects the destination granularity`() {
        assertEquals(monday, navigation("habits")?.anchorDate)
        assertEquals(monday, navigation("goals")?.anchorDate)
        assertEquals(monday.withDayOfMonth(1), navigation("chronicle")?.anchorDate)
        assertEquals(monday.plusDays(2), navigation("day")?.anchorDate)
        assertEquals(monday.plusDays(2), navigation("trends")?.anchorDate)
        assertNull(navigation("settings")?.anchorDate)
        assertNull(navigation("day", "2026-02-30"))
    }

    @Test fun `Battle Plan uses visible lane order and selected project without task notes`() {
        val first = task(1, projectId = 4, position = 1).copy(description = "private notes")
        val project = first.project!!
        val screen = BattlePlanUiState(projects = listOf(project), selectedScope = BattlePlanScope.project(project),
            tasks = listOf(task(2, projectId = 4, position = 2), task(3, projectId = 5), first,
                task(4, projectId = 4, status = TaskStatus.Completed))).assistantContext()
        assertEquals(AssistantScreenContext(AssistantPage.battle_plan, tasks = listOf(Row(1, "Task 1"), Row(2, "Task 2")),
            rows = listOf(Row(4, project.name)), selected_ids = listOf("4")), screen)
    }

    @Test fun `recurring captures series titles without descriptions or a previous filter's rows`() {
        val series = RecurringTemplate(
            id = 7, title = "Weekly review", description = "private notes", taskTypeId = null, taskType = null,
            mode = RecurrenceMode.Scheduled, status = RecurrenceStatus.Active, frequency = RecurrenceFrequency.Weekly,
            interval = 1, weekdays = listOf(1), monthDay = null, quotaCount = null, startDate = monday, endDate = null,
            cycleLimit = null, urgency = null, importance = null, pausedAt = null, endedAt = null,
            createdAt = Instant.EPOCH, updatedAt = Instant.EPOCH, checklistItems = emptyList(), upcoming = emptyList(),
            currentTasks = emptyList(), cadence = "Weekly", nextOccurrence = monday,
        )
        val state = RecurringUiState(templates = listOf(series))
        assertEquals(AssistantScreenContext(AssistantPage.recurring, rows = listOf(Row(7, "Weekly review"))), state.assistantContext())
        assertTrue(state.copy(loading = true).assistantContext().rows.isEmpty())
    }

    @Test fun `Task Types includes only matches in displayed group order`() {
        val state = TypesUiState(groups = listOf(
            TypeGroup("work", listOf(TaskType(7, "work/call", 0), TaskType(8, "work/read", 0))),
            TypeGroup("home", listOf(TaskType(2, "home/call", 0))),
        ), input = "call", loading = false)
        assertEquals(listOf(Row(7, "work/call"), Row(2, "home/call")), state.assistantContext().rows)
    }

    @Test fun `rows preserve Unicode and do not renumber references after an invalid ID`() {
        val label = "🌱".repeat(500)
        val screen = AssistantScreenContext(AssistantPage.task_types, rows = List(201) { Row(it, label + "!") })
        assertEquals(List(200) { Row(it, label) }, screen.bounded().rows)
        val first = Row("🌱".repeat(100), "first")
        assertEquals(listOf(first), screen.copy(rows = listOf(first, Row("a".repeat(101), "second"), Row(3, "third"))).bounded().rows)
    }

    @Test fun `Time Goals uses the displayed week and goal ID rather than type ID`() {
        val period = GoalPeriod(monday, monday.plusDays(6), 60, 0.0, "pending", emptyList())
        val goal = TimeGoal(23, 8, "work/read", "week", 1, monday, null, 60, null, monday.plusWeeks(1), period, emptyMap())
        val week = TimeGoalsWeek(monday.plusDays(2), monday, monday, ZoneOffset.UTC, Instant.EPOCH, listOf(goal))
        assertEquals(AssistantScreenContext(AssistantPage.goals, monday.toString(), rows = listOf(Row(23, "work/read"))),
            TimeGoalsUiState(goals = week).assistantContext())
    }

    @Test fun `calendar dates and Trends report boundaries are independent`() {
        val dates = listOf(monday.plusDays(1), monday)
        val state = ChronicleUiState(monthStart = monday.withDayOfMonth(1), anchor = monday.plusDays(2), trends = report,
            archived = dates.associateWith { ArchivedDay(it, 1, 0, false) })
        assertEquals(AssistantScreenContext(AssistantPage.chronicle, "2026-09-01",
            rows = dates.sorted().map { Row(it.toString(), "1 planned") }), state.calendarContext())
        assertEquals(AssistantScreenContext(AssistantPage.trends, report.start, end_date = report.end,
            rows = listOf(Row("work", "Work"))), state.trendsContext())
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test fun `first calendar navigation honors its date and Back restores the prior Trends selection`() = runTest {
        val dispatcher = StandardTestDispatcher(testScheduler)
        Dispatchers.setMain(dispatcher)
        try {
            val calls = mutableListOf<List<Any?>>()
            val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
                calls += args!!.dropLast(1)
                when (method.name) {
                    "chronicleMonth" -> ChronicleMonthDto("2026-09", "2026-10-02", emptyList())
                    "trends" -> report
                    else -> error(method.name)
                }
            } as TimeboxApi
            val model = ChronicleViewModel(TimeboxRepository(api, dispatcher))
            model.open(monday)
            advanceUntilIdle()
            assertEquals(listOf("2026-09"), calls.single())
            assertEquals(monday.withDayOfMonth(1), model.state.value.monthStart)
            model.openRange(monday, monday.plusDays(6))
            advanceUntilIdle()
            val saved = model.state.value.trendSelection
            model.setPeriod("month")
            advanceUntilIdle()
            model.selectView(ChronicleView.Trends, saved)
            advanceUntilIdle()
            assertEquals(listOf("custom", null, report.start, report.end), calls.last())
        } finally {
            Dispatchers.resetMain()
        }
    }

    @Test fun `planning refresh recognizes a first confirmation but not a restored or repeated receipt`() {
        val proposal = PlanningProposal("id", "conversation", "run", "move", "Move", emptyList(), "Confirm", Instant.EPOCH)
        val pending = AssistantState(exchanges = listOf(AssistantExchange("move it", planningProposal = proposal)))
        val applied = pending.copy(planningChanges = mapOf("id" to PlanningProposalState("applied")))
        assertTrue(applied.planningAppliedSince(pending))
        assertFalse(applied.planningAppliedSince(AssistantState()))
        assertFalse(applied.planningAppliedSince(applied))
    }
}
