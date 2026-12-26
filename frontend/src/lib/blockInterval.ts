import type { TimeBlock } from './api'
import {
  addDaysIso, calendarIsoDateInTimeZone, formatMinuteLabel24, instantMicroseconds, MINUTES_PER_DAY,
  minuteInTimeZone, zonedLocalDateTimeToIso,
} from './time'

export type BlockDay = { date: string; timezone: string }
export type ExactInterval = { start_at: string; end_at: string }
export type DayInterval = { day: BlockDay; start: number; end: number; clipped: boolean; interval: ExactInterval }

/** An offline grid plan may omit both instants. Never use grid minutes for a partial record. */
export function requiresInterval(block: Pick<TimeBlock, 'start_minute' | 'end_minute' | 'start_at' | 'end_at' | 'duration_minutes'>) {
  return !!(block.start_at || block.end_at) || (block.duration_minutes ?? 0) > block.end_minute - block.start_minute
}

/** Unlike the clipped card positions, these minutes can be negative or past 24:00. */
export function intervalOnDay(day: BlockDay, block: Pick<TimeBlock, 'start_at' | 'end_at'>): DayInterval | undefined {
  const { start_at, end_at } = block
  if (!start_at || !end_at || !(Date.parse(start_at) < Date.parse(end_at))) return
  const position = (instant: string) => {
    const date = calendarIsoDateInTimeZone(instant, day.timezone)
    const days = (Date.parse(date) - Date.parse(day.date)) / 86_400_000
    return days * MINUTES_PER_DAY + minuteInTimeZone(instant, day.timezone)
  }
  const start = position(start_at)
  const end = position(end_at)
  // An exclusive end at exactly 24:00 still belongs to the first Day alone.
  const clipped = start < 0 || end > MINUTES_PER_DAY || (end === MINUTES_PER_DAY && withinMinute(end_at) > 0)
  return { day, start, end, clipped, interval: { start_at, end_at } }
}

export function dateAtMinute(date: string, minute: number) {
  return addDaysIso(date, Math.floor(minute / MINUTES_PER_DAY))
}

export function instantAtMinute(day: BlockDay, minute: number) {
  return zonedLocalDateTimeToIso(`${dateAtMinute(day.date, minute)}T${formatMinuteLabel24(minute)}`, day.timezone)
}

export function datedRange(date: string, start: number, end: number) {
  const label = (minute: number) => {
    const localDate = new Date(dateAtMinute(date, minute))
    const shortDate = localDate.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })
    return `${shortDate} ${formatMinuteLabel24(minute)}`
  }
  return `${label(start)} – ${label(end)}`
}

/** Offset from the previous minute boundary, in microseconds. */
export function withinMinute(instant: string) {
  const remainder = Number(instantMicroseconds(instant) % 60_000_000n)
  return remainder < 0 ? remainder + 60_000_000 : remainder
}

export function elapsedMinutes({ start_at, end_at }: ExactInterval) {
  return Number(instantMicroseconds(end_at) - instantMicroseconds(start_at)) / 60_000_000
}

export function shiftInstant(instant: string, minutes: number) {
  const shifted = new Date(Date.parse(instant) + minutes * 60_000).toISOString()
  return shifted.slice(0, 19) + (instant.match(/\.\d+/)?.[0] ?? '') + 'Z'
}

/** Preserve elapsed time and sub-minute precision. The grid cannot disambiguate
 * repeated times or represent a shift that skips over a clock change. */
export function shiftInterval(saved: DayInterval, minutes: number): ExactInterval {
  const shift = (instant: string, minute: number) => {
    const value = shiftInstant(instant, minutes)
    const requested = instantAtMinute(saved.day, minute + minutes)
    if (Math.floor(Date.parse(value) / 60_000) !== Date.parse(requested) / 60_000) {
      throw new Error('A clock change affects this move. Choose different times.')
    }
    return value
  }
  return {
    start_at: shift(saved.interval.start_at, saved.start),
    end_at: shift(saved.interval.end_at, saved.end),
  }
}
