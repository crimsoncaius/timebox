/** 30-minute grid (matches backend). */
export const SLOT_MINUTES = 30
/** Pixel height per 30-minute row in the day timeline UI. */
export const TIMELINE_SLOT_HEIGHT_PX = 46
export const MINUTES_PER_DAY = 24 * 60

/** Keep API precision when comparing instants. Date.parse alone truncates after milliseconds. */
export function instantMicroseconds(value: string) {
  const fraction = (value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0')
  return BigInt(Date.parse(value)) * 1000n + BigInt(fraction.slice(3, 6))
}

/** Convert an IANA-zone wall-clock minute to an authoritative UTC instant. */
export function zonedLocalDateTimeToIso(local: string, timezone: string, occurrence?: 'earlier' | 'later'): string {
  const candidates = zonedLocalDateTimeCandidates(local, timezone)
  if (!candidates.length) throw new Error('That local time does not exist in the configured timezone')
  if (candidates.length > 1 && !occurrence) throw new Error('That local time occurs twice; choose the earlier or later occurrence')
  return occurrence === 'later' ? candidates[candidates.length - 1] : candidates[0]
}

/**
 * Wall-clock to instant for plain date/time inputs that have no occurrence picker.
 *
 * Unlike `zonedLocalDateTimeToIso`, this never throws: an ambiguous autumn time
 * takes the earlier occurrence, and a spring-forward gap (no such instant) takes
 * the first valid minute after it, so a deadline the user typed still saves.
 */
export function zonedLocalToIso(localValue: string, timezone: string): string {
  if (!localValue) return ''
  const local = localValue.length === 10 ? `${localValue}T00:00` : localValue
  for (let offset = 0; offset < 24 * 60; offset += 1) {
    let candidates: string[]
    try {
      candidates = zonedLocalDateTimeCandidates(shiftLocalMinutes(local, offset), timezone)
    } catch {
      return ''
    }
    if (candidates.length) return candidates[0]
  }
  return ''
}

function shiftLocalMinutes(local: string, minutes: number): string {
  if (!minutes) return local
  const [date, time] = local.split('T')
  const [y, m, d] = date.split('-').map(Number)
  const [hh, mm] = time.split(':').map(Number)
  const shifted = new Date(Date.UTC(y, m - 1, d, hh, mm + minutes))
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${shifted.getUTCFullYear()}-${pad(shifted.getUTCMonth() + 1)}-${pad(shifted.getUTCDate())}`
    + `T${pad(shifted.getUTCHours())}:${pad(shifted.getUTCMinutes())}`
}

/** All valid instants, ordered chronologically; usable offline by date/time editors. */
export function zonedLocalDateTimeCandidates(local: string, timezone: string): string[] {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(local)
  if (!match) throw new Error('Use a complete date and minute')
  const desired = match.slice(1).map(Number)
  const wanted = Date.UTC(desired[0], desired[1] - 1, desired[2], desired[3], desired[4])
  const normalized = new Date(wanted)
  if (
    normalized.getUTCFullYear() !== desired[0]
    || normalized.getUTCMonth() !== desired[1] - 1
    || normalized.getUTCDate() !== desired[2]
    || normalized.getUTCHours() !== desired[3]
    || normalized.getUTCMinutes() !== desired[4]
  ) throw new Error('Use a valid local date and minute')

  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  })
  const partsAt = (value: number) => {
    const values = Object.fromEntries(formatter.formatToParts(new Date(value)).map((part) => [part.type, part.value]))
    return [Number(values.year), Number(values.month), Number(values.day), Number(values.hour), Number(values.minute)]
  }
  const offsets = new Set<number>()
  for (let hour = -36; hour <= 36; hour += 1) {
    const probe = wanted + hour * 3600000
    const p = partsAt(probe)
    offsets.add(Date.UTC(p[0], p[1] - 1, p[2], p[3], p[4]) - probe)
  }
  return [...offsets].map(offset => wanted - offset)
    .filter(instant => partsAt(instant).every((value, index) => value === desired[index]))
    .sort((a, b) => a - b).map(instant => new Date(instant).toISOString())
}

/** Calendar math in UTC to match API `YYYY-MM-DD` dates. */
export function addDaysIso(iso: string, delta: number): string {
  const [y, m, d] = iso.split('-').map(Number)
  if (!y || !m || !d) return iso
  const dt = new Date(Date.UTC(y, m - 1, d))
  dt.setUTCDate(dt.getUTCDate() + delta)
  return dt.toISOString().slice(0, 10)
}

/** First day of the month containing `iso` (`YYYY-MM-DD`), UTC. */
export function firstOfMonthIso(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  if (!y || !m || !d) return iso
  return `${y}-${String(m).padStart(2, '0')}-01`
}

/** Move to the first day of the month `delta` months from the month containing `iso`. */
export function addMonthsIso(iso: string, delta: number): string {
  const [y, m, d] = iso.split('-').map(Number)
  if (!y || !m || !d) return iso
  const dt = new Date(Date.UTC(y, m - 1 + delta, 1))
  return dt.toISOString().slice(0, 10)
}

export type MonthGridCell = { iso: string; inMonth: boolean }

/**
 * 42 cells (6×7), week starting Monday, UTC calendar dates matching API `YYYY-MM-DD`.
 */
export function monthGridForIso(iso: string): MonthGridCell[] {
  const [y, m, d] = iso.split('-').map(Number)
  if (!y || !m || !d) return []
  const first = new Date(Date.UTC(y, m - 1, 1))
  const startWeekday = (first.getUTCDay() + 6) % 7
  const gridStart = new Date(Date.UTC(y, m - 1, 1))
  gridStart.setUTCDate(gridStart.getUTCDate() - startWeekday)
  const out: MonthGridCell[] = []
  for (let i = 0; i < 42; i++) {
    const cell = new Date(gridStart)
    cell.setUTCDate(cell.getUTCDate() + i)
    const cellIso = cell.toISOString().slice(0, 10)
    const cy = cell.getUTCFullYear()
    const cm = cell.getUTCMonth() + 1
    out.push({ iso: cellIso, inMonth: cy === y && cm === m })
  }
  return out
}

/** Month + year label for the month containing `iso` (UTC). */
export function monthYearLabelForIso(iso: string, locale?: string): string {
  const first = firstOfMonthIso(iso)
  const [y, mo] = first.split('-').map(Number)
  if (!y || !mo) return ''
  const dt = new Date(Date.UTC(y, mo - 1, 1))
  return dt.toLocaleDateString(locale ?? undefined, {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

/** Short weekday labels for the app's Monday-first calendar rows. */
export const WEEKDAY_LABELS_MON_FIRST = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'] as const

/** 24-hour label for minute 0–1439 (e.g. 08:00, 08:30). */
export function formatMinuteLabel24(minuteFromMidnight: number): string {
  const m = ((minuteFromMidnight % MINUTES_PER_DAY) + MINUTES_PER_DAY) % MINUTES_PER_DAY
  const h = Math.floor(m / 60)
  const min = m % 60
  return `${String(h).padStart(2, '0')}:${String(min).padStart(2, '0')}`
}

const normMinute = (minuteFromMidnight: number) =>
  ((minuteFromMidnight % MINUTES_PER_DAY) + MINUTES_PER_DAY) % MINUTES_PER_DAY

/**
 * Google Calendar–style time range, e.g. "4:15 – 5:45am", "9 – 10:30am", "11:30am – 1:15pm".
 * Uses an en dash between start and end; single am/pm when both times share the same half of the day.
 */
export function formatTimeRangeGcal12(startMin: number, endMin: number): string {
  // Running Actual Blocks retain seconds for geometry; labels show whole minutes.
  const s = normMinute(Math.floor(startMin))
  const e = normMinute(Math.floor(endMin))
  const sH = Math.floor(s / 60)
  const eH = Math.floor(e / 60)
  const sPart = s % 60
  const ePart = e % 60
  const toCompact = (h24: number, min: number) => {
    const h12 = h24 % 12 === 0 ? 12 : h24 % 12
    return min === 0 ? String(h12) : `${h12}:${String(min).padStart(2, '0')}`
  }
  const sameHalf = sH < 12 === eH < 12
  const a = toCompact(sH, sPart)
  const b = toCompact(eH, ePart)
  if (sameHalf) {
    const p = sH < 12 ? 'am' : 'pm'
    return `${a} – ${b}${p}`
  }
  return `${a}${sH < 12 ? 'am' : 'pm'} – ${b}${eH < 12 ? 'am' : 'pm'}`
}

/** Hour line label for the time gutter, e.g. "4 AM" (12-hour clock). */
export function formatHourLabelGcal12(minuteFromMidnight: number): string {
  const m = normMinute(minuteFromMidnight)
  const h24 = Math.floor(m / 60)
  const h12 = h24 % 12 === 0 ? 12 : h24 % 12
  const p = h24 < 12 ? 'AM' : 'PM'
  return `${h12} ${p}`
}

/** `YYYY-MM-DD` for the calendar day of `date` in `timeZone` (IANA), matching API day strings. */
export function calendarIsoDateInTimeZone(date: Date | string, timeZone: string): string {
  return new Intl.DateTimeFormat('sv-SE', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(typeof date === 'string' ? new Date(date) : date)
}

function intPart(parts: Intl.DateTimeFormatPart[], type: string): number {
  const raw = parts.find((p) => p.type === type)?.value
  if (raw === undefined) return 0
  const n = Number.parseInt(raw, 10)
  return Number.isFinite(n) ? n : 0
}

/** Minutes from local midnight in `timeZone`, with fractional seconds (0 ≤ x < 1440). */
export function minuteOfDayWithSecondsInTimeZone(date: Date, timeZone: string): number {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone,
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date)
  const h = intPart(parts, 'hour')
  const m = intPart(parts, 'minute')
  const s = intPart(parts, 'second')
  return h * 60 + m + s / 60
}

/** Whole minutes from local midnight in `timeZone`, for an ISO instant. */
export function minuteInTimeZone(instant: string, timeZone: string): number {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone,
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(new Date(instant))
  return intPart(parts, 'hour') * 60 + intPart(parts, 'minute')
}

/** Every Day spans midnight to midnight (ADR 0020). */
export const DAY_MINUTE_RANGE: { readonly start: number; readonly end: number } = { start: 0, end: MINUTES_PER_DAY }

/**
 * Maps pointer distance from the lane's top edge to a slot-aligned minute in the visible window.
 * Caps the slot index so coordinates above the lane (negative Y clamped to 0) cannot yield a minute
 * below `visibleStartMin`, and coordinates past the lane bottom cannot exceed the last row.
 */
export function minuteFromPointerYInVisibleLane(
  yFromLaneTop: number,
  visibleStartMin: number,
  visibleEndMin: number,
  slotHeightPx: number,
): number {
  const range = visibleEndMin - visibleStartMin
  if (range <= 0 || slotHeightPx <= 0) return visibleStartMin
  const rowCount = Math.max(1, Math.floor(range / SLOT_MINUTES))
  const maxIdx = rowCount - 1
  const idx = Math.min(maxIdx, Math.max(0, Math.floor(Math.max(0, yFromLaneTop) / slotHeightPx)))
  return visibleStartMin + idx * SLOT_MINUTES
}

/** Same-lane blocks sorted by start; used to clamp resize so edges cannot cross neighbors. */
export interface TimeBlockLike {
  id: number
  start_minute: number
  end_minute: number
}

/**
 * Hard limits for resizing a block without overlapping another block in the same lane.
 * - Start edge cannot go below previous block's end (or 0).
 * - End edge cannot go above next block's start (or end of day).
 */
export function sameLaneResizeBounds(
  sortedSameLaneBlocks: TimeBlockLike[],
  blockId: number,
): { minStartMinute: number; maxEndMinute: number } {
  const sorted = [...sortedSameLaneBlocks].sort((a, b) => a.start_minute - b.start_minute)
  const idx = sorted.findIndex((b) => b.id === blockId)
  if (idx === -1) {
    return { minStartMinute: 0, maxEndMinute: MINUTES_PER_DAY }
  }
  const minStartMinute = idx > 0 ? sorted[idx - 1].end_minute : 0
  const maxEndMinute = idx < sorted.length - 1 ? sorted[idx + 1].start_minute : MINUTES_PER_DAY
  return { minStartMinute, maxEndMinute }
}

/**
 * Resize limits for a draft block that is not yet in the lane list: the free gap
 * `[minStartMinute, maxEndMinute)` that fully contains `[start, end)`.
 * Falls back to full day when no gap fits (invalid or degenerate interval).
 */
export function gapBoundsForDraft(
  sameLaneBlocks: TimeBlockLike[],
  start: number,
  end: number,
): { minStartMinute: number; maxEndMinute: number } {
  if (end <= start) {
    return { minStartMinute: 0, maxEndMinute: MINUTES_PER_DAY }
  }
  const sorted = [...sameLaneBlocks].sort((a, b) => a.start_minute - b.start_minute)
  let cursor = 0
  for (const b of sorted) {
    const gapLo = cursor
    const gapHi = b.start_minute
    if (start >= gapLo && end <= gapHi) {
      return { minStartMinute: gapLo, maxEndMinute: gapHi }
    }
    cursor = Math.max(cursor, b.end_minute)
  }
  const gapLo = cursor
  const gapHi = MINUTES_PER_DAY
  if (start >= gapLo && end <= gapHi) {
    return { minStartMinute: gapLo, maxEndMinute: gapHi }
  }
  return { minStartMinute: 0, maxEndMinute: MINUTES_PER_DAY }
}
