package com.timebox.android.ui.day

import com.timebox.android.data.DAY_END_MINUTES
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TimeBlock
import com.timebox.android.ui.durationShort
import java.time.Instant
import java.time.LocalDate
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
internal fun minuteAt(item: ColumnItem, y: Int, gridPx: Float): Float {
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
internal fun sameClockScrollDistance(items: List<ColumnItem>, lineY: Int, gridPx: Float, delta: Int): Float? {
    val current = itemAtReadingLine(items, lineY) ?: return null
    val minute = minuteAt(current, lineY, gridPx)
    val target = items.firstOrNull { it.index == current.index + delta }
        ?: ColumnItem(current.index + delta, current.top + delta * current.size, current.size)
    return (target.top + clockScrollOffset(minute, target.size - gridPx, gridPx, lineY)).toFloat()
}

/** The clock time under the reading line, held while a pinch changes the grid's height. */
internal data class ClockAnchor(val index: Int, val minute: Float, val headerPx: Float) {
    /** Where the list rests so [minute] stays at [lineY] on a grid [gridPx] tall. */
    fun target(gridPx: Float, lineY: Int) = ScrollTarget(index, clockScrollOffset(minute, headerPx, gridPx, lineY))
}

internal fun clockAnchor(items: List<ColumnItem>, lineY: Int, gridPx: Float): ClockAnchor? =
    itemAtReadingLine(items, lineY)?.let { ClockAnchor(it.index, minuteAt(it, lineY, gridPx), it.size - gridPx) }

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

/** How far to auto-scroll while a saved block is held near an edge, never past its own date's [item]. */
internal fun edgeScrollStep(pointerY: Float, viewportTop: Float, viewportBottom: Float, edgeZonePx: Float, stepPx: Float, item: ColumnItem?): Float {
    item ?: return 0f
    val viewportHeight = viewportBottom - viewportTop
    return when {
        pointerY < viewportTop + edgeZonePx -> (-stepPx).coerceAtLeast(item.top.toFloat().coerceAtMost(0f))
        pointerY > viewportBottom - edgeZonePx -> stepPx.coerceAtMost((item.top + item.size - viewportHeight).coerceAtLeast(0f))
        else -> 0f
    }
}

/** Minutes on a date's Planned and Actual lanes. */
internal data class LaneTotals(val planned: Int, val actual: Int)

internal fun Day.laneTotals() = LaneTotals(
    planned = lane(Lane.Planned).sumOf { it.endMinute - it.startMinute },
    actual = actualBlocks.sumOf { it.durationMinutes },
)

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
        val clock = "%02d:%02d".format(local.hour, local.minute)
        return if (local.toLocalDate() == day.date) clock else "${local.format(weekdayShortFormatter)} $clock"
    }
    return MidnightContinuation(fromPrevious, intoNext, "${label(start)} \u2013 ${label(end)}")
}
