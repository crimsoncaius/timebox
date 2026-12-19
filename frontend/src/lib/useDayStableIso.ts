import { useState } from 'react'
import { calendarIsoDateInTimeZone } from './time'

/**
 * Keeps the first `nowIso` seen for each calendar day in `timeZone`, so values
 * that depend only on today's date keep their identity while the clock moves
 * within the day. Server deltas move `server_now_iso` on every sync.
 */
export function useDayStableIso(nowIso: string, timeZone: string): string {
  const key = `${calendarIsoDateInTimeZone(nowIso, timeZone)}|${timeZone}`
  const [held, setHeld] = useState({ key, nowIso })
  if (held.key !== key) setHeld({ key, nowIso })
  return held.key === key ? held.nowIso : nowIso
}
