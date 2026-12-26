import type { DayRead, TimeBlock } from './api'
import { requiresInterval, shiftInstant, shiftInterval, withinMinute, type DayInterval, type ExactInterval } from './blockInterval'
import {
  addDaysIso, DAY_MINUTE_RANGE, minuteInTimeZone, minuteOfDayWithSecondsInTimeZone,
  SLOT_MINUTES, zonedLocalToIso,
} from './time'

/** Historical corrections cannot include time that has not occurred. */
export function actualPlacementEnd(day: DayRead): number {
  if (day.date < day.meta.today) return DAY_MINUTE_RANGE.end
  if (day.date > day.meta.today) return 0
  return Math.min(DAY_MINUTE_RANGE.end,
    Math.floor(minuteOfDayWithSecondsInTimeZone(new Date(day.meta.server_now_iso), day.meta.timezone)))
}

export const NO_NEARBY_BLOCK_SPACE = 'No available space in this day'

/** A midnight projection can hide hours between the grip and the saved endpoint.
 * Trim those first, keeping the card against midnight until the endpoint enters this Day. */
export function clippedEdgeResize(day: Pick<DayRead, 'date' | 'meta'>, block: TimeBlock, edge: 'start' | 'end') {
  const { start_at, end_at, start_minute, end_minute } = block
  const fromStart = edge === 'start'
  if (!start_at || !end_at || (fromStart ? start_minute !== 0 : end_minute !== DAY_MINUTE_RANGE.end)) return

  const zone = day.meta.timezone
  const midnight = Date.parse(zonedLocalToIso(fromStart ? day.date : addDaysIso(day.date, 1), zone))
  const start = Date.parse(start_at)
  const end = Date.parse(end_at)
  if (!(fromStart ? start < midnight : end > midnight)) return
  // The other side of midnight is outside this lane: allow trimming, never extending into it.
  return (delta: number) => {
    const trim = Math.min(fromStart ? delta : -delta, Math.floor((end - start) / 60_000) - 1)
    if (trim <= 0) return
    const at = fromStart ? start + trim * 60_000 : end - trim * 60_000
    const instant = shiftInstant(fromStart ? start_at : end_at, fromStart ? trim : -trim)
    return {
      start: fromStart && at > midnight ? minuteInTimeZone(instant, zone) : start_minute,
      end: !fromStart && at < midnight ? minuteInTimeZone(instant, zone) : end_minute,
      interval: fromStart ? { start_at: instant, end_at } : { start_at, end_at: instant },
    }
  }
}

type OccupiedRange = Pick<TimeBlock, 'start_minute' | 'end_minute' | 'start_at' | 'end_at'>

type MovePlacement = { start: number; end: number; interval?: ExactInterval; error?: string }

/** A whole-minute move must clear the neighbor's seconds too, including on release. */
export function moveObstacles(others: OccupiedRange[], interval?: ExactInterval) {
  const startOffset = interval ? withinMinute(interval.start_at) : 0
  const endOffset = interval ? withinMinute(interval.end_at) : 0
  return others.map(other => ({
    start_minute: other.start_minute - (endOffset > (other.start_at ? withinMinute(other.start_at) : 0) ? 1 : 0),
    end_minute: other.end_minute + (startOffset < (other.end_at ? withinMinute(other.end_at) : 0) ? 1 : 0),
  }))
}

/** Resolve the whole record first. Only its intersection with this Day sets the card geometry. */
export function movePlacement(
  whole: DayInterval | undefined, block: TimeBlock, delta: number,
  others: OccupiedRange[], visibleStart: number, visibleEnd: number,
): MovePlacement {
  const original = { start: block.start_minute, end: block.end_minute }
  if (!delta) return original
  if (!whole && requiresInterval(block)) {
    return { ...original, error: 'The full block times are unavailable. Reload Day before moving it.' }
  }
  const { start, end } = whole ?? original
  const duration = end - start
  const endOffset = whole ? withinMinute(whole.interval.end_at) : 0
  const occupied = moveObstacles(others, whole?.interval)
  // Only an already clipped edge may travel outside the grid. Keep part of the
  // record on this Day. The plan API and activity journal check the other date too.
  const min = start < 0 ? 1 - duration : visibleStart
  const max = end > DAY_MINUTE_RANGE.end || (end === DAY_MINUTE_RANGE.end && endOffset)
    ? visibleEnd + duration - 1 : visibleEnd - (endOffset ? 1 : 0)
  const landing = nearestBlockStart(occupied, start + delta, duration, min, max, 1)
  if (landing == null) return { ...original, error: NO_NEARBY_BLOCK_SPACE }
  if (landing === start) return original
  const position = { start: Math.max(visibleStart, landing), end: Math.min(visibleEnd, landing + duration) }
  if (!whole) return position
  try {
    const interval = shiftInterval(whole, landing - start)
    // Ordinary Planned grid edits retain their offline minute-patch semantics.
    if (!whole.clipped && block.lane === 'planned' && !withinMinute(interval.start_at) && !endOffset) return position
    return { ...position, interval }
  } catch {
    return { ...original, error: 'A clock change affects this move. Choose another time in Block details.' }
  }
}

/** Closest full-duration placement; exact boundaries are valid and equal distances prefer later. */
export function nearestBlockStart(
  occupied: OccupiedRange[],
  intendedStart: number,
  duration: number,
  visibleStart: number,
  visibleEnd: number,
  minimumDuration = SLOT_MINUTES,
): number | null {
  if (duration < minimumDuration || duration > visibleEnd - visibleStart) return null
  let nearest: number | null = null
  let gapStart = visibleStart
  const considerGap = (end: number) => {
    if (end - gapStart < duration) return
    const candidate = Math.max(gapStart, Math.min(intendedStart, end - duration))
    const distance = Math.abs(candidate - intendedStart)
    if (nearest === null || distance < Math.abs(nearest - intendedStart)
      || (distance === Math.abs(nearest - intendedStart) && candidate > nearest)) nearest = candidate
  }
  for (const block of [...occupied].sort((a, b) => a.start_minute - b.start_minute)) {
    if (block.end_minute <= visibleStart || block.start_minute >= visibleEnd) continue
    considerGap(block.start_minute)
    gapStart = Math.max(gapStart, block.end_minute)
  }
  considerGap(visibleEnd)
  return nearest
}

/** Validate the preview as-is; release must never pick a replacement destination. */
export function blockRangeAvailable(
  occupied: OccupiedRange[], start: number, end: number, visibleStart: number, visibleEnd: number,
  minimumDuration = SLOT_MINUTES,
): boolean {
  return end - start >= minimumDuration && start >= visibleStart && end <= visibleEnd
    && !occupied.some(block => start < block.end_minute && block.start_minute < end)
}
