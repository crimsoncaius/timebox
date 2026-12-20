import { calendarIsoDateInTimeZone } from '../../lib/time'
import type { ActivitySnapshot } from './activityRepository'

export interface QuickInterpretation {
  request_id: string
  assistant?: boolean
  action: 'track' | 'stop' | null
  message: string
  task_type_id: number | null
  task_id: number | null
  task?: { title: string } | null
  block_name: string | null
  received_at: string
  effective_at: string | null
  effective_end?: string | null
  timing?: string | null
  timezone: string
  retry_window_seconds?: number
}

export function quickTrackingKind(result: QuickInterpretation, snapshot: ActivitySnapshot, now: number) {
  if (result.action !== 'track' && result.action !== 'stop') throw new Error(result.message || 'Describe one activity to track.')
  if (snapshot.reporting_timezone !== result.timezone) throw new Error('Reporting Time Zone changed. Try again.')
  const day = (time: number) => calendarIsoDateInTimeZone(new Date(time), result.timezone)
  const received = Date.parse(result.received_at)
  const start = Date.parse(result.effective_at ?? '')
  if (!(start <= received)) throw new Error('Choose a time no later than now.')
  if (now < received - 5000 || now > received + (result.retry_window_seconds ?? 900) * 1000 || day(now) !== day(received)) {
    throw new Error('This command expired. Correct the activity in Day.')
  }
  const overlaps = (end: number) => snapshot.records.some(row => Date.parse(row.start_at) < end && (!row.end_at || Date.parse(row.end_at) > start))
  if (result.effective_end == null && day(start) !== day(received)) throw new Error('Specify both a start and an end for an earlier day.')
  if (result.action === 'stop') {
    if (result.effective_end != null) throw new Error('Stop tracking requires one time.')
    return overlaps(Infinity) ? 'stop' : null
  }
  if (!snapshot.task_types?.some(type => type.id === result.task_type_id)) throw new Error('Task Types changed. Try again.')
  if (result.effective_end != null) {
    const end = Date.parse(result.effective_end)
    if (!(start < end && end <= received)) throw new Error('Choose a positive interval ending no later than now.')
    if (overlaps(end)) throw new Error('This interval overlaps recorded activity. Correct it in Day.')
    return 'add'
  }
  const current = snapshot.current
  if (!current) return 'start'
  if (current.task_type_id === result.task_type_id && current.name === result.block_name && current.task_id === result.task_id) {
    const previous = Date.parse(current.start_at)
    if (start < previous && overlaps(previous)) return 'switch'
    return result.timing === 'extract' && start !== previous ? 'edit' : null
  }
  return 'switch'
}
