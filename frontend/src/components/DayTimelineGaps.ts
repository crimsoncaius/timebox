import type { DayRead } from '../lib/api'

const MIN_GAP_MINUTES = 15

export type UntrackedGap = {
  start_minute: number
  end_minute: number
  start_at: string
  end_at: string
}

export function untrackedGaps(day: DayRead, today: string, now: Date, nowMinute: number): UntrackedGap[] {
  if (day.date > today || !day.actual_blocks.length) return []
  const [first, ...remaining] = [...day.actual_blocks].sort((a, b) => (
    Date.parse(a.actual_block.start_at) - Date.parse(b.actual_block.start_at)
  ))
  const gaps: UntrackedGap[] = []
  const todayLimit = day.date === today ? now.getTime() : null
  let previous = first
  const appendGap = (end_minute: number, end_at: string) => {
    const start_minute = previous.end_minute
    const start_at = previous.actual_block.end_at
    if (start_at && end_minute - start_minute >= MIN_GAP_MINUTES
      && Date.parse(end_at) - Date.parse(start_at) >= MIN_GAP_MINUTES * 60_000) {
      gaps.push({ start_minute, end_minute, start_at, end_at })
    }
  }
  for (const block of remaining) {
    if (todayLimit !== null && Date.parse(block.actual_block.start_at) >= todayLimit) break
    appendGap(block.start_minute, block.actual_block.start_at)
    const previousEnd = previous.actual_block.end_at
    const blockEnd = block.actual_block.end_at
    if (previousEnd && (!blockEnd || Date.parse(blockEnd) > Date.parse(previousEnd))) previous = block
  }
  if (todayLimit !== null) appendGap(Math.floor(nowMinute), now.toISOString())
  return gaps
}
