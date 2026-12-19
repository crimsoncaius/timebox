package com.timebox.android.ui.day

import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.ReportingTime
import com.timebox.android.data.TimeBlock
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.hhmm
import java.time.Duration
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.abs

private val weekday = DateTimeFormatter.ofPattern("EEE", Locale.ENGLISH)
private val clock = DateTimeFormatter.ofPattern("HH:mm", Locale.ENGLISH)

internal fun ZonedDateTime.occurrenceMark(): String =
    if (offset != withEarlierOffsetAtOverlap().offset) "²" else ""

internal data class DayClockLabel(
    val range: String,
    val minutes: Int,
    val change: String?,
    val explanation: String?,
    val startMark: String,
    val endMark: String,
)

internal fun ExactInterval.label(zone: ZoneId, date: LocalDate? = null): DayClockLabel {
    val start = startAt.atZone(zone)
    val end = endAt.atZone(zone)
    fun edge(at: ZonedDateTime): String {
        val prefix = if (at.toLocalDate() == date) "" else "${at.format(weekday)} "
        return prefix + at.format(clock) + at.occurrenceMark()
    }
    val minutes = Duration.between(startAt, endAt).toMinutes().toInt()
    val delta = (end.offset.totalSeconds - start.offset.totalSeconds) / 60
    val amount = durationShort(abs(delta))
    val change = when {
        delta > 0 -> "Clocks +$amount"
        delta < 0 -> "Clocks −$amount"
        else -> null
    }
    val notes = buildList {
        if (change != null) {
            val transition = zone.rules.nextTransition(startAt)
            val whenChanged = transition?.dateTimeBefore?.format(clock)?.let { " at $it" }.orEmpty()
            add("Clocks go ${if (delta > 0) "forward" else "back"} $amount$whenChanged. Elapsed time is ${durationShort(minutes)}.")
        }
        if (start.occurrenceMark().isNotEmpty() || end.occurrenceMark().isNotEmpty()) add("² marks the second occurrence.")
    }
    return DayClockLabel("${edge(start)} – ${edge(end)}", minutes, change, notes.joinToString(" ").ifEmpty { null },
        if (start.toLocalDate() == date) start.occurrenceMark() else "",
        if (end.toLocalDate() == date) end.occurrenceMark() else "",
    )
}

// Mirror planned_intervals.interval when only the start falls in a spring gap.
internal fun ColumnSpan.gridInterval(zone: ZoneId): ExactInterval {
    val left = columnDateTime(start).atZone(zone).toInstant()
    val right = columnDateTime(end).atZone(zone).toInstant()
    return ExactInterval(left, if (right < left) left.plusSeconds(minutes * 60L) else right)
}

internal fun plannedLabel(day: Day, block: TimeBlock?, start: Int, end: Int): DayClockLabel? {
    val zone = ZoneId.of(day.timezone)
    val interval = if (block?.planStartAt != null && block.planEndAt != null && start == block.startMinute && end == block.endMinute) {
        ExactInterval(block.planStartAt, block.planEndAt)
    } else {
        val span = ColumnSpan(columnMinute(day.date, start), columnMinute(day.date, end))
        if (listOf(span.start, span.end).any { zone.rules.getValidOffsets(columnDateTime(it)).isEmpty() }) return null
        span.gridInterval(zone)
    }
    return interval.label(zone, day.date)
}

// Use the same edge resolution for the finger readout and the tracking correction.
internal fun actualLanding(block: TimeBlock, day: Day, days: Collection<Day>, original: ColumnSpan, span: ColumnSpan): ExactInterval? {
    val record = day.actualBlocks.firstOrNull { it.actualBlock.id == block.actualBlockId }?.actualBlock ?: return null
    val zone = ZoneId.of(day.timezone)
    val others = days.flatMap { it.actualBlocks }.map { it.actualBlock }.filter { it.id != record.id }
    fun at(minute: Int) = ReportingTime.candidates(columnDateTime(minute), zone).singleOrNull()
    val start = if (span.start == original.start) record.startAt else
        others.mapNotNull { it.endAt }.filter { columnMinute(it, zone) == span.start }.maxOrNull() ?: at(span.start)
    val end = if (span.end == original.end) record.endAt else
        others.map { it.startAt }.filter { columnMinute(it, zone) == span.end }.minOrNull() ?: at(span.end)
    return ExactInterval(start ?: return null, end ?: return null)
}

internal fun landingLabel(block: TimeBlock, day: Day, days: Collection<Day>, original: ColumnSpan, span: ColumnSpan): DayClockLabel? {
    val zone = ZoneId.of(day.timezone)
    val interval = when {
        block.lane == Lane.Actual -> actualLanding(block, day, days, original, span)
        span == original && block.planStartAt != null && block.planEndAt != null -> ExactInterval(block.planStartAt, block.planEndAt)
        else -> exactSave(block, day, span) ?: span.gridInterval(zone)
    } ?: return null
    return interval.takeIf { it.endAt > it.startAt }?.label(zone)
}

internal data class SwipeClock(val shift: Int, val hint: String)

internal fun swipeClock(date: LocalDate, minute: Int, zone: ZoneId): SwipeClock? {
    val local = date.atStartOfDay().plusMinutes(minute.toLong())
    val transition = zone.rules.getTransition(local) ?: return null
    val prefix = "${date.format(weekday)} · ${hhmm(minute)}"
    return if (transition.isGap) SwipeClock(transition.duration.toMinutes().toInt(), "$prefix is skipped → ${local.atZone(zone).format(clock)}")
    else SwipeClock(0, "$prefix occurs twice · first occurrence")
}
