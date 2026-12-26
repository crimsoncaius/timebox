package com.timebox.android.ui

import java.time.LocalDate
import java.time.Instant
import java.time.ZoneId

/** Stable route names shared by in-app navigation and future notification intents. */
object AppRoutes {
    const val DateArg = "date"
    const val TaskIdArg = "taskId"
    const val BlockIdArg = "blockId"
    const val TemplateIdArg = "templateId"

    const val DayPattern = "day/{$DateArg}?blockId={$BlockIdArg}"
    const val Chronicle = "chronicle"
    const val Trends = "trends"
    const val AppActivity = "app-activity"
    const val Habits = "habits"
    const val WorkoutIdArg = "workoutId"
    const val Workouts = "workouts?$WorkoutIdArg={$WorkoutIdArg}"
    const val WorkoutPlugins = "settings/workouts"
    const val TimeGoals = "time-goals"
    const val Review = "assistant/review"
    const val TaskChangeHistoryPattern = "$Review/task/{$TaskIdArg}"
    internal const val OpenReviewQueue = "openReviewQueue"
    const val BattlePlan = "battle-plan"
    const val TaskDetailPattern = "battle-plan/task/{$TaskIdArg}"
    const val Recurring = "battle-plan/recurring"
    const val RecurringNew = "battle-plan/recurring/new"
    const val RecurringDetailPattern = "battle-plan/recurring/{$TemplateIdArg}"
    const val RecurringEditPattern = "battle-plan/recurring/{$TemplateIdArg}/edit"
    const val Types = "types"
    const val Assistant = "assistant"
    const val Settings = "settings"
    const val ThemePreview = "settings/theme-preview"

    const val TaskDeepLinkPattern = "timebox://battle-plan/task/{$TaskIdArg}"
    const val DayDeepLinkPattern = "timebox://day/{$DateArg}?blockId={$BlockIdArg}"
    const val TodayArg = "today"
    const val TodayDeepLink = "timebox://day/$TodayArg"

    fun today(now: Instant, reportingTimezone: String): String = day(now.atZone(ZoneId.of(reportingTimezone)).toLocalDate())

    fun day(date: LocalDate, blockId: Int? = null): String =
        "day/$date" + (blockId?.let { "?blockId=$it" } ?: "")
    fun workouts(id: String? = null) = "workouts" + (id?.let { "?$WorkoutIdArg=${android.net.Uri.encode(it)}" } ?: "")
    fun taskDetail(taskId: Int): String = "battle-plan/task/$taskId"
    fun taskChangeHistory(taskId: Int): String = "$Review/task/$taskId"
    fun recurringDetail(templateId: Int): String = "battle-plan/recurring/$templateId"
    fun recurringEdit(templateId: Int): String = "battle-plan/recurring/$templateId/edit"
    fun taskDeepLink(taskId: Int): String = "timebox://battle-plan/task/$taskId"
}
