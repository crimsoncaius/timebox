package com.timebox.android.ui.assistant

import com.timebox.android.ui.AppRoutes
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import java.time.LocalDate

@Serializable
enum class AssistantPage(val route: String) {
    day(AppRoutes.DayPattern), habits(AppRoutes.Habits), assistant(AppRoutes.Assistant),
    goals(AppRoutes.TimeGoals), settings(AppRoutes.Settings), chronicle(AppRoutes.Chronicle),
    battle_plan(AppRoutes.BattlePlan), recurring(AppRoutes.Recurring);
}

@Serializable
data class AssistantScreenContext(
    val page: AssistantPage,
    val date: String? = null,
    val habits: List<Row> = emptyList(),
    val tasks: List<Row> = emptyList(),
    val selected_ids: List<String> = emptyList(),
) {
    @Serializable
    data class Row(val id: String, val label: String) {
        constructor(id: Int, label: String) : this(id.toString(), label)
    }

    internal fun bounded() = copy(
        habits = habits.boundedRows(), tasks = tasks.boundedRows(), selected_ids = selected_ids.take(200),
    )

    private fun List<Row>.boundedRows() = take(200).map { row ->
        val end = row.label.offsetByCodePoints(0, row.label.codePointCount(0, row.label.length).coerceAtMost(500))
        row.copy(label = row.label.take(end))
    }
}

data class AssistantNavigation(val page: AssistantPage, val date: LocalDate?) {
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
