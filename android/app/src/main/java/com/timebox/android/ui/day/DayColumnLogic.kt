package com.timebox.android.ui.day

import com.timebox.android.data.DAY_END_MINUTES
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.MIN_ACTUAL_BLOCK_MINUTES
import com.timebox.android.data.MIN_PLANNED_BLOCK_MINUTES
import com.timebox.android.data.TimeBlock
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.hhmm
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale
import kotlin.math.roundToInt

/** A block as drawn on one date's timeline. The date names the page its times and saves belong to. */
data class BlockRef(val date: LocalDate, val id: Int)

/** Day column items are dates counted from this fixed origin, so scrolling never re-pages. */
private val DAY_COLUMN_ORIGIN: LocalDate = LocalDate.of(2000, 1, 1)
internal val DAY_COLUMN_COUNT: Int = ChronoUnit.DAYS.between(DAY_COLUMN_ORIGIN, LocalDate.of(2101, 1, 1)).toInt()

internal fun dayColumnIndex(date: LocalDate): Int =
    ChronoUnit.DAYS.between(DAY_COLUMN_ORIGIN, date).toInt().coerceIn(0, DAY_COLUMN_COUNT - 1)

internal fun dayColumnDate(index: Int): LocalDate = DAY_COLUMN_ORIGIN.plusDays(index.toLong())

/** The reading line sits this far down the column's viewport; the date under it is the shown date. */
internal const val READING_LINE_FRACTION = 0.3f

/** One laid-out date item: [top] is its offset from the viewport's top, and its last pixels are the 24-hour grid. */
internal data class ColumnItem(val index: Int, val top: Int, val size: Int)

/** Where the list should rest: [offset] pixels of item [index] scrolled above the viewport's top. */
internal data class ScrollTarget(val index: Int, val offset: Int)

/** The item under the reading line at [lineY], or the nearest one when the line falls between items. */
internal fun itemAtReadingLine(items: List<ColumnItem>, lineY: Int): ColumnItem? =
    items.firstOrNull { lineY >= it.top && lineY < it.top + it.size }
        ?: items.minByOrNull { minOf(kotlin.math.abs(it.top - lineY), kotlin.math.abs(it.top + it.size - lineY)) }

/** The clock minute at [y] inside [item], whose grid of [gridPx] pixels ends the item. */
internal fun minuteAt(item: ColumnItem, y: Float, gridPx: Float): Float {
    val header = item.size - gridPx
    return ((y - item.top - header) * DAY_END_MINUTES / gridPx).coerceIn(0f, DAY_END_MINUTES.toFloat())
}

/** The scroll offset that puts [minute] at [anchorY] in an item whose grid starts [headerPx] down. */
internal fun clockScrollOffset(minute: Float, headerPx: Float, gridPx: Float, anchorY: Int): Int =
    (headerPx + minute * gridPx / DAY_END_MINUTES - anchorY).roundToInt()

/**
 * How far to scroll so the reading line shows the same clock time [delta] dates away.
 * An item that is not laid out is assumed to have the current item's header.
 */
internal fun sameClockScrollDistance(items: List<ColumnItem>, lineY: Int, gridPx: Float, delta: Int, shift: Int = 0): Float? {
    val current = itemAtReadingLine(items, lineY) ?: return null
    val minute = minuteAt(current, lineY.toFloat(), gridPx)
    val target = items.firstOrNull { it.index == current.index + delta }
        ?: ColumnItem(current.index + delta, current.top + delta * current.size, current.size)
    return (target.top + clockScrollOffset(minute + shift, target.size - gridPx, gridPx, lineY)).toFloat()
}

/** The clock time under the reading line, held while a pinch changes the grid's height. */
internal data class ClockAnchor(val index: Int, val minute: Float, val headerPx: Float) {
    /** Where the list rests so [minute] stays at [lineY] on a grid [gridPx] tall. */
    fun target(gridPx: Float, lineY: Int) = ScrollTarget(index, clockScrollOffset(minute, headerPx, gridPx, lineY))
}

internal fun clockAnchor(items: List<ColumnItem>, lineY: Int, gridPx: Float): ClockAnchor? =
    itemAtReadingLine(items, lineY)?.let { ClockAnchor(it.index, minuteAt(it, lineY.toFloat(), gridPx), it.size - gridPx) }

/**
 * Where navigation to [date] rests: the opening minute at the reading line, or just below the top
 * when it is a first block. The reading line always stays inside [date], so it stays the shown date.
 */
internal fun navigationTarget(
    date: LocalDate,
    opening: InitialScroll,
    headerPx: Float,
    gridPx: Float,
    lineY: Int,
    headroomPx: Int,
): ScrollTarget {
    val anchor = if (opening.oneThirdDown) lineY else headroomPx
    val offset = clockScrollOffset(opening.minute.toFloat(), headerPx, gridPx, anchor)
    return ScrollTarget(dayColumnIndex(date), offset.coerceAtMost((headerPx + gridPx).toInt() - lineY - 1))
}

/**
 * How far to auto-scroll while a held block's finger is near the viewport's top or bottom. It never
 * scrolls past [roomTop] or [roomBottom], the viewport y's where the block's room begins and ends.
 */
internal fun edgeScrollStep(pointerY: Float, viewportHeight: Float, edgeZonePx: Float, stepPx: Float, roomTop: Float, roomBottom: Float): Float = when {
    pointerY < edgeZonePx -> (-stepPx).coerceAtLeast(roomTop.coerceAtMost(0f))
    pointerY > viewportHeight - edgeZonePx -> stepPx.coerceAtMost((roomBottom - viewportHeight).coerceAtLeast(0f))
    else -> 0f
}

/**
 * A position on the column's wall-clock axis, in minutes from its origin. Each date adds its
 * 1440-minute grid, so minute 1440 of one date is minute 0 of the next and a divider adds no time.
 */
internal fun columnMinute(date: LocalDate, minute: Int): Int = dayColumnIndex(date) * DAY_END_MINUTES + minute

/** The column minute [instant] reads on [zone]'s wall clock, rounded down. */
internal fun columnMinute(instant: Instant, zone: ZoneId): Int =
    instant.atZone(zone).let { columnMinute(it.toLocalDate(), it.hour * 60 + it.minute) }

/** The wall-clock time at column [minute]: midnight plus the grid's minutes, as the backend reads a grid plan. */
internal fun columnDateTime(minute: Int): LocalDateTime = DAY_COLUMN_ORIGIN.atStartOfDay().plusMinutes(minute.toLong())

/** A block's whole interval on the column's axis, end exclusive. */
data class ColumnSpan(val start: Int, val end: Int) {
    val minutes: Int get() = end - start
    val dates: List<LocalDate>
        get() = (Math.floorDiv(start, DAY_END_MINUTES)..Math.floorDiv(end - 1, DAY_END_MINUTES)).map(::dayColumnDate)
    fun shift(minutes: Int) = ColumnSpan(start + minutes, end + minutes)
    /** True when the span lies on [date]'s grid alone. */
    fun within(date: LocalDate): Boolean = columnMinute(date, 0).let { start >= it && end <= it + DAY_END_MINUTES }
}

/**
 * [block]'s whole interval, read from its card on [day]: the plan's or record's instants, which may
 * reach another date, or else the card's minutes, as for a running record or a plan edited offline.
 */
internal fun realSpan(block: TimeBlock, day: Day): ColumnSpan {
    val zone = ZoneId.of(day.timezone)
    val record = if (block.lane == Lane.Actual) day.actualBlocks.firstOrNull { it.actualBlock.id == block.actualBlockId }?.actualBlock else null
    val start = if (block.lane == Lane.Planned) block.planStartAt else record?.startAt
    val end = if (block.lane == Lane.Planned) block.planEndAt else record?.endAt
    return if (start != null && end != null) ColumnSpan(columnMinute(start, zone), columnMinute(end, zone))
    else ColumnSpan(columnMinute(day.date, block.startMinute), columnMinute(day.date, block.endMinute))
}

/** Where a held block may go: the loaded dates either side of the date it was taken from, and its lane's other blocks there. */
internal data class LaneRoom(val bounds: ColumnSpan, val occupied: List<ColumnSpan>, val minimumMinutes: Int) {
    /** The bounds widened to [original], so a block already reaching past them keeps its place but reaches no further. */
    fun reach(original: ColumnSpan) = ColumnSpan(minOf(bounds.start, original.start), maxOf(bounds.end, original.end))

    /** True when [span], edited from [original], stays within reach and overlaps none of the room's blocks. */
    fun fits(original: ColumnSpan, span: ColumnSpan): Boolean =
        span.minutes in minimumMinutes..DAY_END_MINUTES &&
            reach(original).let { span.start >= it.start && span.end <= it.end } &&
            occupied.none { it.start < span.end && span.start < it.end }
}

/** The dates whose pages have loaded, which are the only ones a drag can know the blocks of. */
internal fun DayUiState.loadedDays(): Map<LocalDate, Day> = pages.mapNotNull { (date, page) -> page.day?.let { date to it } }.toMap()

/**
 * The room for [block], taken from its card on [date]: that date and each loaded neighbour. An
 * unloaded one bounds it, so a drop never covers a date whose blocks are unknown. An Actual Block
 * also stays before now.
 */
internal fun laneRoom(days: Map<LocalDate, Day>, date: LocalDate, block: TimeBlock): LaneRoom {
    val day = days.getValue(date)
    val dates = listOfNotNull(date.minusDays(1).takeIf { it in days }, date, date.plusDays(1).takeIf { it in days })
    val end = columnMinute(dates.last(), DAY_END_MINUTES)
    val now = columnMinute(day.today, minOf(DAY_END_MINUTES, day.nowMinuteAt() ?: 0))
    val bounds = ColumnSpan(columnMinute(dates.first(), 0), if (block.lane == Lane.Actual) minOf(end, now) else end)
    val occupied = dates.flatMap { d ->
        val other = days.getValue(d)
        other.lane(block.lane).filter { it.id != block.id }.map { realSpan(it, other) }
    }.distinct()
    return LaneRoom(bounds, occupied, if (block.lane == Lane.Planned) MIN_PLANNED_BLOCK_MINUTES else MIN_ACTUAL_BLOCK_MINUTES)
}

/** Where a held block sits: [card] follows the finger, and [landing] is where a drop saves it, or null when nothing fits. */
internal data class ColumnDrag(val card: ColumnSpan, val landing: ColumnSpan?)

/**
 * Applies a snapped [delta] of wall-clock minutes to [original] for [mode]. A moved card stays within
 * reach and lands in the nearest gap; a resized edge stops at its first neighbour, at most 24 hours
 * from the other edge.
 */
internal fun resolveColumnDrag(mode: DragMode, original: ColumnSpan, delta: Int, room: LaneRoom): ColumnDrag {
    val (lower, upper) = room.reach(original)
    val minimumMinutes = room.minimumMinutes
    return when (mode) {
        DragMode.Move -> {
            val wanted = original.shift(delta)
            val card = wanted.shift((lower - wanted.start).coerceAtLeast(0)).let { it.shift((upper - it.end).coerceAtMost(0)) }
            val start = nearestAvailableBlockStart(room.occupied.map { it.start to it.end }, wanted.start, original.minutes,
                lower, upper, minimumMinutes)
            ColumnDrag(card, start?.let { ColumnSpan(it, it + original.minutes) })
        }
        DragMode.ResizeStart -> {
            val neighbour = room.occupied.filter { it.end <= original.start }.maxOfOrNull { it.end } ?: lower
            val floor = minOf(original.start, maxOf(lower, neighbour, original.end - DAY_END_MINUTES))
            val span = ColumnSpan((original.start + delta).coerceAtLeast(floor).coerceAtMost(original.end - minimumMinutes), original.end)
            ColumnDrag(span, span)
        }
        DragMode.ResizeEnd -> {
            val neighbour = room.occupied.filter { it.start >= original.end }.minOfOrNull { it.start } ?: upper
            val ceiling = maxOf(original.end, minOf(upper, neighbour, original.start + DAY_END_MINUTES))
            val span = ColumnSpan(original.start, (original.end + delta).coerceAtMost(ceiling).coerceAtLeast(original.start + minimumMinutes))
            ColumnDrag(span, span)
        }
    }
}

/** The column minute under viewport [y]. A divider reads as its date's midnight, so crossing one adds no time. */
internal fun columnMinuteAt(items: List<ColumnItem>, y: Float, gridPx: Float): Double? =
    itemAtReadingLine(items, y.roundToInt())?.let { it.index.toDouble() * DAY_END_MINUTES + minuteAt(it, y, gridPx) }

/**
 * The viewport y of column [minute] as a block's top edge, or as its bottom edge when [isEnd]: a bottom
 * edge at midnight closes the earlier date rather than following the next date's divider. A date that is
 * not laid out is taken to be as tall as the nearest one that is.
 */
internal fun columnEdgeY(items: List<ColumnItem>, minute: Int, gridPx: Float, isEnd: Boolean): Float? {
    val index = Math.floorDiv(if (isEnd) minute - 1 else minute, DAY_END_MINUTES)
    val item = items.firstOrNull { it.index == index }
        ?: items.minByOrNull { kotlin.math.abs(it.index - index) }?.let { ColumnItem(index, it.top + (index - it.index) * it.size, it.size) }
        ?: return null
    return item.top + item.size - gridPx + (minute - index * DAY_END_MINUTES) * gridPx / DAY_END_MINUTES
}

/** A held block's times, naming the weekday of an edge off [date]: "23:00 – Sun 01:30", with "24:00" for [date]'s own midnight. */
internal fun columnRangeLabel(span: ColumnSpan, date: LocalDate): String {
    val base = columnMinute(date, 0)
    fun label(minute: Int, onDate: Boolean): String {
        if (onDate) return hhmm(minute - base)
        val time = columnDateTime(minute)
        return "${time.format(weekdayShortFormatter)} ${hhmm(time.hour * 60 + time.minute)}"
    }
    return "${label(span.start, span.start in base until base + DAY_END_MINUTES)} \u2013 " +
        label(span.end, span.end in base + 1..base + DAY_END_MINUTES)
}

/** A Planned Block's one exact interval, which may cross midnight. */
internal data class ExactInterval(val startAt: Instant, val endAt: Instant)

/**
 * The exact interval [block], edited from its card on [day], saves as at [span], or null when it
 * starts and stays on [day]'s grid, where the grid patch keeps it and planner sync can queue it
 * offline. Each edge moves by its own wall-clock minutes, so an untouched edge keeps its instant and
 * a moved exact plan keeps its seconds.
 */
internal fun exactSave(block: TimeBlock, day: Day, span: ColumnSpan): ExactInterval? {
    val original = realSpan(block, day)
    if (original.within(day.date) && span.within(day.date)) return null
    val zone = ZoneId.of(day.timezone)
    fun edge(exact: Instant?, minute: Int, delta: Int): Instant {
        val at = exact?.atZone(zone) ?: columnDateTime(minute).atZone(zone)
        return if (delta == 0) at.toInstant() else at.toLocalDateTime().plusMinutes(delta.toLong()).atZone(zone).toInstant()
    }
    return ExactInterval(
        edge(block.planStartAt, original.start, span.start - original.start),
        edge(block.planEndAt, original.end, span.end - original.end),
    )
}

/** This date with [block] at [startAt]–[endAt], clipped to the date as the server projects it, or without it when it no longer touches the date. */
internal fun Day.withPlannedInterval(block: TimeBlock, startAt: Instant, endAt: Instant): Day {
    val zone = ZoneId.of(timezone)
    val dayStart = date.atStartOfDay(zone).toInstant()
    val dayEnd = date.plusDays(1).atStartOfDay(zone).toInstant()
    val others = blocks.filterNot { it.id == block.id }
    if (endAt <= dayStart || startAt >= dayEnd) return copy(blocks = others)
    fun minute(at: Instant) = at.atZone(zone).let { it.hour * 60 + it.minute }
    return copy(blocks = others + block.copy(
        startMinute = if (startAt <= dayStart) 0 else minute(startAt),
        endMinute = if (endAt >= dayEnd) DAY_END_MINUTES else minute(endAt),
        startPosition = null,
        endPosition = null,
        preciseDurationMinutes = Duration.between(startAt, endAt).toMillis() / 60_000.0,
        planStartAt = startAt,
        planEndAt = endAt,
    ))
}

/** This date with [card] clipped to [span], or without it when [span] misses the date. Its record's details follow once saved. */
internal fun Day.withCardSpan(card: TimeBlock, span: ColumnSpan): Day {
    val base = columnMinute(date, 0)
    val start = maxOf(span.start, base) - base
    val end = minOf(span.end, base + DAY_END_MINUTES) - base
    if (start >= end) return copy(blocks = blocks.filterNot { it.id == card.id })
    val moved = (blocks.firstOrNull { it.id == card.id } ?: card).copy(startMinute = start, endMinute = end, startPosition = null, endPosition = null)
    return copy(blocks = if (blocks.any { it.id == card.id }) blocks.map { if (it.id == card.id) moved else it } else blocks + moved)
}

/** This date with block [id]'s card as it was on [previous], the same date before an edit. */
internal fun Day.withCardOf(id: Int, previous: Day?): Day =
    copy(blocks = blocks.filterNot { it.id == id } + previous?.blocks.orEmpty().filter { it.id == id })

/** Minutes on a date's Planned and Actual lanes. */
internal data class LaneTotals(val planned: Int, val actual: Int)

internal fun Day.laneTotals(): LaneTotals {
    val zone = ZoneId.of(timezone)
    val midnight = date.atStartOfDay(zone).toInstant()
    val next = date.plusDays(1).atStartOfDay(zone).toInstant()
    val planned = lane(Lane.Planned).sumOf { block ->
        val interval = if (block.planStartAt != null && block.planEndAt != null) {
            ExactInterval(block.planStartAt, block.planEndAt)
        } else realSpan(block, this).gridInterval(zone)
        Duration.between(maxOf(midnight, interval.startAt), minOf(next, interval.endAt)).toMillis().coerceAtLeast(0)
    }
    return LaneTotals((planned / 60_000).toInt(), actualBlocks.sumOf { it.durationMinutes })
}

private val dividerFormatter = DateTimeFormatter.ofPattern("EEEE d MMMM", Locale.ENGLISH)
private val weekdayShortFormatter = DateTimeFormatter.ofPattern("EEE", Locale.ENGLISH)

/** The divider at the top of a date: "Saturday 19 December", marked " · Today" on Today. */
internal fun dateDividerTitle(date: LocalDate, today: LocalDate?): String =
    date.format(dividerFormatter) + if (date == today) " \u00B7 Today" else ""

private val sheetDateFormatter = DateTimeFormatter.ofPattern("EEE d MMM", Locale.ENGLISH)

/** A sheet's kicker names its date ("Planned block · Sun 20 Dec") when it differs from the date at the reading line. */
internal fun sheetKicker(base: String, sheetDate: LocalDate, shownDate: LocalDate): String =
    if (sheetDate == shownDate) base else "$base \u00B7 ${sheetDate.format(sheetDateFormatter)}"

/**
 * The chip naming the date that just ended and its nonzero totals: "Fri · Planned 6h · Actual 4h 35m".
 * Null when that date has no totals to report, so the divider shows only the new date's title.
 */
internal fun endedDateChip(ended: LocalDate, totals: LaneTotals?): String? = listOfNotNull(
    totals?.planned?.takeIf { it > 0 }?.let { "Planned ${durationShort(it)}" },
    totals?.actual?.takeIf { it > 0 }?.let { "Actual ${durationShort(it)}" },
).takeIf { it.isNotEmpty() }?.let { (listOf(ended.format(weekdayShortFormatter)) + it).joinToString(" \u00B7 ") }

/**
 * A block that crosses one of its date's midnights. Its card draws flat corners on the crossing
 * side and shows the full range, naming the other date's weekday: "Fri 22:30 – 00:45".
 */
internal data class MidnightContinuation(val fromPrevious: Boolean, val intoNext: Boolean, val range: String)

/** How [block] meets [day]'s midnights, or null when it starts and ends on [day]. */
internal fun midnightContinuation(block: TimeBlock, day: Day): MidnightContinuation? {
    val zone = runCatching { ZoneId.of(day.timezone) }.getOrNull() ?: return null
    val (start, end) = if (block.lane == Lane.Planned) {
        (block.planStartAt ?: return null) to (block.planEndAt ?: return null)
    } else {
        val actual = day.actualBlocks.firstOrNull { it.actualBlock.id == block.actualBlockId }?.actualBlock ?: return null
        actual.startAt to actual.endAt
    }
    val fromPrevious = start < day.date.atStartOfDay(zone).toInstant()
    // A running block reaches past every date before Today.
    val intoNext = if (end == null) day.date < day.today else end > day.date.plusDays(1).atStartOfDay(zone).toInstant()
    if (!fromPrevious && !intoNext) return null
    fun label(instant: Instant?): String {
        instant ?: return "now"
        val local = instant.atZone(zone)
        val clock = "%02d:%02d".format(local.hour, local.minute) + local.occurrenceMark()
        return if (local.toLocalDate() == day.date) clock else "${local.format(weekdayShortFormatter)} $clock"
    }
    return MidnightContinuation(fromPrevious, intoNext, "${label(start)} \u2013 ${label(end)}")
}
