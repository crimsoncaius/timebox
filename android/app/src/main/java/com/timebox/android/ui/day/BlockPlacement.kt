package com.timebox.android.ui.day

import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.MIN_ACTUAL_BLOCK_MINUTES
import com.timebox.android.data.MIN_PLANNED_BLOCK_MINUTES
import com.timebox.android.ui.planning.PlanningDraftPlacement
import kotlin.math.abs

internal const val NO_NEARBY_BLOCK_SPACE = "No available space in this day"

/** Resolves a drag within the configured day without changing duration or other placements. */
internal fun nearestPlanningDragStart(
    day: Day,
    drafts: List<PlanningDraftPlacement>,
    movingTaskId: Int?,
    intendedStart: Int,
    durationMinutes: Int,
): Int? {
    val occupied = (
        day.lane(Lane.Planned).map { it.startMinute to it.endMinute } +
            drafts.filter { it.date == day.date && it.taskId != movingTaskId }
                .map { it.startMinute to it.endMinute }
        )
    return nearestAvailableBlockStart(occupied, intendedStart, durationMinutes, day.visibleStart, day.visibleEnd)
}

/** The start nearest [intendedStart] for a new Actual Block, before now and clear of recorded time. */
internal fun nearestActualStart(day: Day, intendedStart: Int, durationMinutes: Int): Int? = nearestAvailableBlockStart(
    day.lane(Lane.Actual).map { it.startMinute to it.endMinute }, intendedStart, durationMinutes,
    day.visibleStart, actualPlacementEnd(day), MIN_ACTUAL_BLOCK_MINUTES,
)

/** The start nearest [intendedStart] where [durationMinutes] fit between [occupied] inside the window, later on ties. */
internal fun nearestAvailableBlockStart(
    occupied: List<Pair<Int, Int>>,
    intendedStart: Int,
    durationMinutes: Int,
    windowStart: Int,
    windowEnd: Int,
    minimumDuration: Int = MIN_PLANNED_BLOCK_MINUTES,
): Int? {
    if (durationMinutes < minimumDuration ||
        durationMinutes > windowEnd - windowStart
    ) return null

    val sortedOccupied = occupied.sortedBy { it.first }

    var nearest: Int? = null
    var gapStart = windowStart
    fun considerGap(gapEnd: Int) {
        if (gapEnd - gapStart < durationMinutes) return
        val candidate = intendedStart.coerceIn(gapStart, gapEnd - durationMinutes)
        val previous = nearest
        if (previous == null || abs(candidate - intendedStart) < abs(previous - intendedStart) ||
            (abs(candidate - intendedStart) == abs(previous - intendedStart) && candidate > previous)
        ) nearest = candidate
    }
    for ((start, end) in sortedOccupied) {
        if (end <= windowStart || start >= windowEnd) continue
        considerGap(start)
        gapStart = maxOf(gapStart, end)
    }
    considerGap(windowEnd)
    return nearest
}

/** Bounds of the existing gap; a planning draft's resize stops at its first neighbour. */
internal fun blockResizeBounds(
    day: Day,
    start: Int,
    end: Int,
    drafts: List<PlanningDraftPlacement> = emptyList(),
    movingTaskId: Int? = null,
): Pair<Int, Int> {
    val occupied = day.lane(Lane.Planned).map { it.startMinute to it.endMinute } +
        drafts.filter { it.date == day.date && it.taskId != movingTaskId }
            .map { it.startMinute to it.endMinute }
    val lower = maxOf(day.visibleStart, occupied.filter { it.second <= start }.maxOfOrNull { it.second } ?: day.visibleStart)
    val upper = minOf(day.visibleEnd, occupied.filter { it.first >= end }.minOfOrNull { it.first } ?: day.visibleEnd)
    return lower to upper
}

/** Use the shared server clock, including elapsed time since the Day was fetched. */
internal fun actualPlacementEnd(day: Day): Int = when {
    day.date < day.today -> day.visibleEnd
    day.date > day.today -> 0
    else -> minOf(day.visibleEnd, day.nowMinuteAt() ?: 0)
}
