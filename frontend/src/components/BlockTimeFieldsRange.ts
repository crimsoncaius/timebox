import type { TimeBlock } from '../lib/api'
import {
  dateAtMinute, elapsedMinutes, instantAtMinute, requiresInterval, shiftInterval, type DayInterval, type ExactInterval,
} from '../lib/blockInterval'
import { errorMessage } from '../lib/errors'
import { formatMinuteLabel24, instantMicroseconds, MINUTES_PER_DAY } from '../lib/time'

export type BlockMinutes = Pick<TimeBlock, 'start_minute' | 'end_minute'>
export type BlockTimeRange = BlockMinutes & Pick<TimeBlock, 'start_at' | 'end_at' | 'duration_minutes'>
export type BlockTimePatch = BlockMinutes | ExactInterval

export function formatBlockMinute(minute: number) {
  return minute === 1440 ? '24:00' : formatMinuteLabel24(minute)
}

export function sameMinutes(left: BlockMinutes, right: BlockMinutes) {
  return left.start_minute === right.start_minute && left.end_minute === right.end_minute
}

export function sameBlockTime(left: BlockTimeRange, right: BlockTimeRange) {
  return sameMinutes(left, right) && left.start_at === right.start_at && left.end_at === right.end_at
}

// Exact intervals travel as a pair. Minute edits only own the edges that changed.
export function changedTimes(patch: BlockTimePatch, expected: BlockTimeRange) {
  return 'start_at' in patch ? patch : {
    ...(patch.start_minute !== expected.start_minute && { start_minute: patch.start_minute }),
    ...(patch.end_minute !== expected.end_minute && { end_minute: patch.end_minute }),
  }
}

export function matchesInterval(expected: ExactInterval, block: BlockTimeRange) {
  const matches = (a: string, b?: string | null) => !!b && instantMicroseconds(a) === instantMicroseconds(b)
  return matches(expected.start_at, block.start_at) && matches(expected.end_at, block.end_at)
}

type TimeEdit = {
  range?: BlockTimePatch
  dates?: { start: string; end: string }
  duration?: number
  confirm?: string | null
  error?: string
}

export function blockTimeEdit(block: BlockTimeRange, whole: DayInterval | undefined,
  start: number | null, end: number | null): TimeEdit {
  if (!whole && requiresInterval(block)) return { error: 'The full block times are unavailable. Reload Day before editing.' }
  if (!whole?.clipped) {
    if (start == null || end == null || start >= end) {
      return { error: 'Enter times as HH:mm, with the end after the start.' }
    }
    const range = { start_minute: start, end_minute: end }
    if (!whole) return { range, duration: end - start }
    // The API keeps untouched instants and shifts both edges together on a move.
    if (start - whole.start === end - whole.end) return { range, duration: elapsedMinutes(whole.interval) }
    try {
      const duration = elapsedMinutes({
        start_at: start === whole.start ? whole.interval.start_at : instantAtMinute(whole.day, start),
        end_at: end === whole.end ? whole.interval.end_at : instantAtMinute(whole.day, end),
      })
      return { range, duration: duration > 0 ? duration : undefined }
    } catch {
      // A skipped or repeated clock minute has no unambiguous preview.
      return { range }
    }
  }
  if (start == null || start === MINUTES_PER_DAY || end == null || start === end) {
    return { error: 'Enter two different times as HH:mm. An earlier end time keeps the block overnight.' }
  }
  try {
    return overnightEdit(whole, start, end)
  } catch (cause) {
    return { error: errorMessage(cause, 'Choose different times.') }
  }
}

/** An ascending pair belongs to the open Day. An overnight pair retains the two
 * dates already shown. Always send both instants, even when a clock reads 00:00. */
function overnightEdit(saved: DayInterval, startMinute: number, endMinute: number) {
  const { day, interval } = saved
  const crossesMidnight = startMinute > endMinute
  const offset = (minute: number) => crossesMidnight ? Math.floor(minute / MINUTES_PER_DAY) * MINUTES_PER_DAY : 0
  const start = offset(saved.start) + startMinute
  const end = offset(saved.end) + endMinute
  const dates = { start: dateAtMinute(day.date, start), end: endMinute === MINUTES_PER_DAY ? day.date : dateAtMinute(day.date, end) }
  const range = start - saved.start === end - saved.end
    ? shiftInterval(saved, start - saved.start)
    : {
        start_at: start === saved.start ? interval.start_at : instantAtMinute(day, start),
        end_at: end === saved.end ? interval.end_at : instantAtMinute(day, end),
      }
  const duration = elapsedMinutes(range)
  if (duration <= 0 || duration > MINUTES_PER_DAY) throw new Error('Choose a positive interval of at most 24 hours.')
  // A single edit can move the untouched clock to another date. Confirm that date first.
  const confirm = Math.abs(start - saved.start) === MINUTES_PER_DAY ? 'Start'
    : Math.abs(end - saved.end) === MINUTES_PER_DAY ? 'End' : null
  return { dates, range, duration, confirm }
}
