import { zonedLocalDateTimeCandidates, zonedLocalDateTimeToIso } from '../../lib/time'
import { localActivityTime } from '../activity/activityTime'

export type ReviewRecord = { id: number; name: string | null; task_type_id: number; task_type: { name: string }; start_at: string; end_at: string | null }
export type ReviewRow = {
  id: number; revision: string; record: ReviewRecord | null; reviewed: boolean; changed_since_review?: boolean
  outcome?: string; correction_available?: boolean
  receipt: { question: string; action: string; record: ReviewRecord; effective_at?: string | null }
}
export type ReviewTaskType = { id: number; name: string }
export type ReviewPage = { items: ReviewRow[]; next_before: number | null; timezone: string; task_types: ReviewTaskType[] }

export type Occurrence = 'earlier' | 'later'
/** A wall-clock value in the Reporting Time Zone; unedited values keep the stored instant exactly. */
export type ZonedValue = { local: string; occurrence?: Occurrence; original?: string }
export const zoned = (instant: string, zone: string): ZonedValue => {
  const local = localActivityTime(instant, zone)
  const candidates = zonedLocalDateTimeCandidates(local, zone)
  return { local, original: instant, occurrence: candidates.length > 1 ? (Date.parse(instant) >= Date.parse(candidates[1]) ? 'later' : 'earlier') : undefined }
}
/** Converts an edited wall-clock time in the Reporting Time Zone to an instant, rejecting gaps and unresolved repeats. */
export function resolveZoned(value: ZonedValue, zone: string) {
  return value.original ?? zonedLocalDateTimeToIso(value.local, zone, value.occurrence)
}
export const reviewIdentity = (record: ReviewRecord) => record.name?.trim() || record.task_type.name
export const isStopReview = (row: ReviewRow) => row.receipt.action === 'stop'
export const canCorrectReview = (row: ReviewRow) => row.record != null && row.correction_available !== false
/** The event as saved now, or as recorded when the receipt no longer has one editable record. */
export function reviewEventTime(row: ReviewRow) {
  const shown = row.record ?? row.receipt.record
  if (!isStopReview(row)) return shown.start_at
  return canCorrectReview(row) && row.record?.end_at ? row.record.end_at : row.receipt.effective_at ?? shown.end_at ?? row.receipt.record.end_at
}
export const reviewDay = (instant: string, zone: string) => new Intl.DateTimeFormat('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(instant))
