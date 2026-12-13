import type { TimeBlock } from '../lib/api'
import { formatMinuteLabel24 } from '../lib/time'

export type BlockMinutes = Pick<TimeBlock, 'start_minute' | 'end_minute'>
export type BlockTimeRange = BlockMinutes & Pick<TimeBlock, 'start_at' | 'end_at'>

export function formatBlockMinute(minute: number) {
  return minute === 1440 ? '24:00' : formatMinuteLabel24(minute)
}

export function sameMinutes(left: BlockMinutes, right: BlockMinutes) {
  return left.start_minute === right.start_minute && left.end_minute === right.end_minute
}

export function sameBlockTime(left: BlockTimeRange, right: BlockTimeRange) {
  return sameMinutes(left, right) && left.start_at === right.start_at && left.end_at === right.end_at
}
