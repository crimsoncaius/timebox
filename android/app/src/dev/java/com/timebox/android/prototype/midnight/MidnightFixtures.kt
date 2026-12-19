package com.timebox.android.prototype.midnight

// PROTOTYPE (#142), throwaway, Dev flavor only. Review-only fixtures and time helpers; no API calls.
// Each block is one record with exact instants, like an exact Planned Block (ADR 0019) or an Actual Block.

import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale

val ZONE: ZoneId = ZoneId.of("Europe/London") // Reporting Time Zone; it has both DST transitions.

enum class PLane { Planned, Actual }
data class Block(val id: String, val lane: PLane, val name: String, val start: Instant, val end: Instant?)
data class Scenario(val key: String, val short: String, val label: String, val focus: LocalDate, val now: Instant, val note: String, val blocks: List<Block>)

private fun i(s: String): Instant = Instant.parse(s)
private fun p(id: String, name: String, s: String, e: String) = Block(id, PLane.Planned, name, i(s), i(e))
private fun a(id: String, name: String, s: String, e: String?) = Block(id, PLane.Actual, name, i(s), e?.let(::i))

// London is UTC+0 in December, so these instants read as wall time.
private val ordinary = Scenario(
    "ordinary", "Ordinary", "Fri 18 → Sat 19 Dec", LocalDate.parse("2026-12-18"), i("2026-12-18T23:50:00Z"),
    "Ops handover crosses into Friday from Thursday. Release notes is planned and running across midnight.",
    listOf(
        p("p0", "Dinner", "2026-12-17T19:00:00Z", "2026-12-17T20:00:00Z"),
        p("p1", "Ops handover", "2026-12-17T23:00:00Z", "2026-12-18T00:30:00Z"),
        p("p2", "Standup", "2026-12-18T09:30:00Z", "2026-12-18T09:45:00Z"),
        p("p3", "Deep work", "2026-12-18T10:00:00Z", "2026-12-18T12:00:00Z"),
        p("p4", "Lunch", "2026-12-18T12:30:00Z", "2026-12-18T13:15:00Z"),
        p("p5", "Design review", "2026-12-18T14:00:00Z", "2026-12-18T15:00:00Z"),
        p("p6", "Pricing memo", "2026-12-18T20:00:00Z", "2026-12-18T21:00:00Z"),
        p("p7", "Release notes", "2026-12-18T22:30:00Z", "2026-12-19T00:45:00Z"),
        p("p8", "Wind down", "2026-12-19T00:45:00Z", "2026-12-19T01:15:00Z"),
        p("p9", "Morning run", "2026-12-19T07:30:00Z", "2026-12-19T08:15:00Z"),
        p("p10", "Groceries", "2026-12-19T10:00:00Z", "2026-12-19T11:00:00Z"),
        a("a0", "Dinner", "2026-12-17T19:10:00Z", "2026-12-17T20:05:00Z"),
        a("a1", "Ops handover", "2026-12-17T23:20:00Z", "2026-12-18T00:40:00Z"),
        a("a2", "Standup", "2026-12-18T09:32:00Z", "2026-12-18T09:50:00Z"),
        a("a3", "Deep work", "2026-12-18T10:05:00Z", "2026-12-18T11:50:00Z"),
        a("a4", "Lunch", "2026-12-18T12:40:00Z", "2026-12-18T13:20:00Z"),
        a("a5", "Design review", "2026-12-18T14:00:00Z", "2026-12-18T15:10:00Z"),
        a("a6", "Pricing memo", "2026-12-18T20:10:00Z", "2026-12-18T20:55:00Z"),
        a("a7", "Email triage", "2026-12-18T22:35:00Z", "2026-12-18T23:10:00Z"),
        a("a8", "Release notes", "2026-12-18T23:10:00Z", null),
    ),
)

// 29 Mar 2026: 01:00 GMT jumps to 02:00 BST at 01:00 UTC. Sunday is 23 hours long.
private val spring = Scenario(
    "spring", "Spring fwd", "Sat 28 → Sun 29 Mar · 23h day", LocalDate.parse("2026-03-28"), i("2026-03-28T23:50:00Z"),
    "Night drive is 23:00 → 02:30 by the clock but only 2h 30m elapse: 01:00–02:00 never happens.",
    listOf(
        p("p1", "Movie", "2026-03-27T22:30:00Z", "2026-03-28T00:30:00Z"),
        p("p2", "Long run", "2026-03-28T08:00:00Z", "2026-03-28T09:30:00Z"),
        p("p3", "Garden", "2026-03-28T14:00:00Z", "2026-03-28T16:00:00Z"),
        p("p4", "Packing", "2026-03-28T21:00:00Z", "2026-03-28T22:00:00Z"),
        p("p5", "Night drive", "2026-03-28T23:00:00Z", "2026-03-29T01:30:00Z"),
        p("p6", "Brunch", "2026-03-29T09:30:00Z", "2026-03-29T10:30:00Z"),
        a("a1", "Movie", "2026-03-27T22:40:00Z", "2026-03-28T00:50:00Z"),
        a("a2", "Long run", "2026-03-28T08:10:00Z", "2026-03-28T09:20:00Z"),
        a("a3", "Garden", "2026-03-28T14:00:00Z", "2026-03-28T15:30:00Z"),
        a("a4", "Packing", "2026-03-28T21:10:00Z", "2026-03-28T22:00:00Z"),
        a("a5", "Night drive", "2026-03-28T23:05:00Z", null),
    ),
)

// 25 Oct 2026: 02:00 BST falls back to 01:00 GMT at 01:00 UTC. Sunday is 25 hours long.
private val fall = Scenario(
    "fall", "Fall back", "Sat 24 → Sun 25 Oct · 25h day", LocalDate.parse("2026-10-24"), i("2026-10-24T22:50:00Z"),
    "Night shift is 23:00 → 02:30 by the clock but 4h 30m elapse: 01:00–02:00 happens twice.",
    listOf(
        p("p1", "Late call", "2026-10-23T22:30:00Z", "2026-10-23T23:30:00Z"),
        p("p2", "Market", "2026-10-24T09:00:00Z", "2026-10-24T10:30:00Z"),
        p("p3", "Party", "2026-10-24T20:00:00Z", "2026-10-24T21:30:00Z"),
        p("p4", "Night shift", "2026-10-24T22:00:00Z", "2026-10-25T02:30:00Z"),
        p("p5", "Brunch", "2026-10-25T11:00:00Z", "2026-10-25T12:00:00Z"),
        a("a1", "Late call", "2026-10-23T22:35:00Z", "2026-10-23T23:45:00Z"),
        a("a2", "Market", "2026-10-24T09:05:00Z", "2026-10-24T10:40:00Z"),
        a("a3", "Party", "2026-10-24T20:10:00Z", "2026-10-24T21:40:00Z"),
        a("a4", "Night shift", "2026-10-24T22:05:00Z", null),
    ),
)

val scenarios = listOf(ordinary, spring, fall)

// ---- time helpers in the Reporting Time Zone ----
fun Instant.date(): LocalDate = atZone(ZONE).toLocalDate()
fun midnight(d: LocalDate): Instant = d.atStartOfDay(ZONE).toInstant()
/** The instant for a wall-clock minute of a date; minutes may run past 1440 or below 0. */
fun zoned(d: LocalDate, minutes: Double): Instant =
    d.atStartOfDay().plusSeconds((minutes * 60).toLong()).atZone(ZONE).toInstant()
fun minutesBetween(a: Instant, b: Instant): Double = Duration.between(a, b).seconds / 60.0
private val clockFmt = DateTimeFormatter.ofPattern("HH:mm", Locale.UK).withZone(ZONE)
private val shortFmt = DateTimeFormatter.ofPattern("EEE d MMM", Locale.UK)
private val longFmt = DateTimeFormatter.ofPattern("EEEE d MMMM", Locale.UK)
private val weekdayFmt = DateTimeFormatter.ofPattern("EEE", Locale.UK)
/** True for an instant in the second pass through a fall-back repeated hour. */
fun isSecondOccurrence(t: Instant): Boolean {
    val tr = ZONE.rules.getTransition(java.time.LocalDateTime.ofInstant(t, ZONE)) ?: return false
    return tr.isOverlap && ZONE.rules.getOffset(t) == tr.offsetAfter
}
/** Clock time; the second pass through a repeated hour is marked ², matching the gutter (01:45²). */
fun clock(t: Instant): String = clockFmt.format(t) + if (isSecondOccurrence(t)) "²" else ""
fun LocalDate.short(): String = shortFmt.format(this)
fun LocalDate.long(): String = longFmt.format(this)
fun LocalDate.weekday(): String = weekdayFmt.format(this)
fun stamp(t: Instant, ref: LocalDate): String = if (t.date() == ref) clock(t) else "${t.date().weekday()} ${clock(t)}"
fun dur(minutes: Double): String {
    val r = Math.round(minutes).toInt(); val h = r / 60; val m = r % 60
    return if (h > 0) (if (m > 0) "${h}h ${m}m" else "${h}h") else "${m}m"
}
fun relative(d: LocalDate, today: LocalDate): String = when (ChronoUnit.DAYS.between(today, d)) {
    0L -> "Today"; -1L -> "Yesterday"; 1L -> "Tomorrow"; else -> "Day"
}
fun endOf(b: Block, now: Instant): Instant = b.end ?: now
fun overlap(b: Block, from: Instant, to: Instant, now: Instant): Double {
    val s = maxOf(b.start, from); val e = minOf(endOf(b, now), to)
    return if (e > s) minutesBetween(s, e) else 0.0
}
fun total(blocks: List<Block>, lane: PLane, from: Instant, to: Instant, now: Instant) =
    blocks.filter { it.lane == lane }.sumOf { overlap(it, from, to, now) }
data class Totals(val planned: Double, val actual: Double, val length: Double)
/** Calendar-date totals clipped at Reporting Time Zone midnights: what Day and reports count today. */
fun dateTotals(blocks: List<Block>, d: LocalDate, now: Instant): Totals {
    val a = midnight(d); val b = midnight(d.plusDays(1))
    return Totals(total(blocks, PLane.Planned, a, b, now), total(blocks, PLane.Actual, a, b, now), minutesBetween(a, b))
}
fun midnightsBetween(from: Instant, to: Instant): List<Instant> {
    val out = mutableListOf<Instant>()
    var d = from.date().plusDays(1)
    while (midnight(d) < to) { if (midnight(d) > from) out += midnight(d); d = d.plusDays(1) }
    return out
}
data class Transition(val at: Instant, val forward: Boolean)
fun transitions(from: Instant, to: Instant): List<Transition> {
    val out = mutableListOf<Transition>()
    var t = ZONE.rules.nextTransition(from)
    while (t != null && t.instant < to) { out += Transition(t.instant, t.isGap); t = ZONE.rules.nextTransition(t.instant) }
    return out
}
/**
 * Lengths are always elapsed time. When the clocks change inside a span, subtracting its clock times gives the
 * wrong answer (00:00 → 03:30 is 2h 30m on spring-forward night), so labels say why.
 */
fun clockChange(a: Instant, b: Instant, short: Boolean = false): String? {
    val tr = ZONE.rules.nextTransition(a) ?: return null
    if (!tr.instant.isBefore(b)) return null
    val by = dur(Math.abs(tr.duration.toMinutes()).toDouble())
    return when {
        short -> if (tr.isGap) "clocks +$by" else "clocks −$by"
        tr.isGap -> "clocks go forward $by at ${hhmm.format(tr.dateTimeBefore)}"
        else -> "clocks go back $by at ${hhmm.format(tr.dateTimeBefore)}"
    }
}
private val hhmm = DateTimeFormatter.ofPattern("HH:mm", Locale.UK)

/** Elapsed length, with the clock change when there is one: "2h 30m · clocks go forward 1h at 01:00". */
fun span(a: Instant, b: Instant, short: Boolean = false): String =
    dur(minutesBetween(a, b)) + (clockChange(a, b, short)?.let { " · $it" } ?: "")

/** Where "same clock time on another date" lands, and what happened when that clock time is skipped or repeated. */
data class SameClock(val at: Instant, val wanted: java.time.LocalDateTime, val skipped: Boolean, val repeated: Boolean)
fun sameClock(from: Instant, days: Long): SameClock {
    val wanted = from.atZone(ZONE).toLocalDateTime().plusDays(days)
    val offsets = ZONE.rules.getValidOffsets(wanted)
    // atZone moves a skipped time forward by the gap and takes the first pass through a repeated one.
    return SameClock(wanted.atZone(ZONE).toInstant(), wanted, skipped = offsets.isEmpty(), repeated = offsets.size > 1)
}
fun SameClock.label(): String = "${at.date().short()} · " + when {
    skipped -> "${hhmm.format(wanted)} is skipped → ${clock(at)}"
    repeated -> "${clock(at)}, first of two"
    else -> clock(at)
}

fun dstLabel(t: Transition) =
    if (t.forward) "Clocks go forward 01:00 → 02:00 · this date is 23h" else "Clocks go back 02:00 → 01:00 · 01:00–02:00 happens twice · 25h"
