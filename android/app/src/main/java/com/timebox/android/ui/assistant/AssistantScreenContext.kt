package com.timebox.android.ui.assistant

import com.timebox.android.data.Lane
import com.timebox.android.ui.AppRoutes
import com.timebox.android.ui.assistant.AssistantScreenContext.Row
import com.timebox.android.ui.battleplan.BattlePlanUiState
import com.timebox.android.ui.battleplan.RecurringUiState
import com.timebox.android.ui.chronicle.ChronicleUiState
import com.timebox.android.ui.chronicle.TimeGoalsUiState
import com.timebox.android.ui.day.DayUiState
import com.timebox.android.ui.types.TypesUiState
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import java.time.LocalDate

@Serializable
enum class AssistantPage(val route: String) {
    day(AppRoutes.DayPattern), habits(AppRoutes.Habits), assistant(AppRoutes.Assistant),
    goals(AppRoutes.TimeGoals), settings(AppRoutes.Settings), chronicle(AppRoutes.Chronicle),
    battle_plan(AppRoutes.BattlePlan), recurring(AppRoutes.Recurring), trends(AppRoutes.Trends),
    task_types(AppRoutes.Types), change_history(AppRoutes.Review), quick("quick");

    internal val supportsAmbient get() = this != assistant
}

@Serializable
data class AssistantScreenContext(
    val page: AssistantPage,
    val date: String? = null,
    val habits: List<Row> = emptyList(),
    val tasks: List<Row> = emptyList(),
    val selected_ids: List<String> = emptyList(),
    val rows: List<Row> = emptyList(),
    val end_date: String? = null,
) {
    @Serializable
    data class Row(val id: String, val label: String) {
        constructor(id: Int, label: String) : this(id.toString(), label)
    }

    internal fun bounded() = copy(
        habits = habits.boundedRows(), tasks = tasks.boundedRows(), rows = rows.boundedRows(),
        selected_ids = selected_ids.take(200).filter { validId(it) },
    )

    private fun validId(id: String) = id.codePointCount(0, id.length) in 1..100

    private fun List<Row>.boundedRows() = take(200).takeWhile { validId(it.id) }.map { row ->
        val end = row.label.offsetByCodePoints(0, row.label.codePointCount(0, row.label.length).coerceAtMost(500))
        row.copy(label = row.label.take(end))
    }
}

internal fun DayUiState.assistantContext() = AssistantScreenContext(
    AssistantPage.day, date.toString(),
    tasks = readyTasks.filterNot { it.id in planningDrafts }.map { Row(it.id, it.title) },
    selected_ids = listOfNotNull(accessibilityPlanningTaskId?.toString(), selectedBlock?.let { block ->
        val id = if (block.lane == Lane.Actual) block.actualBlockId ?: block.id else block.id
        if (id > 0) "${block.lane.wire}_block:$id" else null
    }),
).bounded()

internal fun BattlePlanUiState.assistantContext() = AssistantScreenContext(
    AssistantPage.battle_plan,
    tasks = visibleTasks.filter { it.id > 0 && it.id !in syncPendingTaskIds }.map { Row(it.id, it.title) },
    rows = projects.map { Row(it.id, it.name) },
    selected_ids = listOfNotNull(selectedScope.projectId?.toString()),
).bounded()

internal fun RecurringUiState.assistantContext() = AssistantScreenContext(
    AssistantPage.recurring,
    rows = if (loading) emptyList() else templates.map { Row(it.id, it.title) },
).bounded()

internal fun TimeGoalsUiState.assistantContext() = AssistantScreenContext(
    AssistantPage.goals, goals?.weekStart?.toString(),
    rows = goals?.goals.orEmpty().map { Row(it.id, it.taskType) },
).bounded()

internal fun TypesUiState.assistantContext() = AssistantScreenContext(
    AssistantPage.task_types,
    rows = visibleGroups.flatMap { group -> group.items.map { Row(it.id, it.name) } },
).bounded()

internal val ChronicleUiState.trendStart get() = trends?.start ?: (if (period == "custom") customStart else anchor)?.toString()
internal val ChronicleUiState.trendEnd get() = trends?.end ?: customEnd?.takeIf { period == "custom" }?.toString()

internal fun ChronicleUiState.trendsContext() = AssistantScreenContext(
    AssistantPage.trends, trendStart, end_date = trendEnd,
    rows = trends?.types.orEmpty().map { Row(it.path, it.name) },
).bounded()

internal fun ChronicleUiState.calendarContext() = AssistantScreenContext(
    AssistantPage.chronicle, monthStart.toString(),
    rows = archived.values.sortedBy { it.date }.map { Row(it.date.toString(), it.summaryLabel) },
    selected_ids = highlightedDays.keys.sorted(),
).bounded()

data class AssistantNavigation(val page: AssistantPage, val date: LocalDate?) {
    internal val anchorDate: LocalDate? get() = date?.let {
        when (page) {
            AssistantPage.habits, AssistantPage.goals -> it.minusDays((it.dayOfWeek.value - 1).toLong())
            AssistantPage.chronicle -> it.withDayOfMonth(1)
            AssistantPage.day, AssistantPage.trends -> it
            else -> null
        }
    }

    companion object {
        internal fun parse(data: JsonObject): AssistantNavigation? {
            val page = AssistantPage.entries.firstOrNull { it.name == (data["page"] as? JsonPrimitive)?.contentOrNull }
                ?: return null
            val date = (data["date"] as? JsonPrimitive)?.contentOrNull?.let { value ->
                if (!Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}").matches(value)) return null
                runCatching { LocalDate.parse(value) }.getOrNull() ?: return null
            }
            return AssistantNavigation(page, date)
        }
    }
}
