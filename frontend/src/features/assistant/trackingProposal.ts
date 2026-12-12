import type { ActualBlock } from '../../lib/api'
import { blockIdentityText } from '../../lib/blockIdentity'
import { canSplit, isTrackingAction, localPlan, localTarget, parseTrackingChange, parseTrackingType, trackingEdit, trackingInstant, type TrackingChange } from './trackingChange'
import type { ActivitySnapshot } from '../activity/activityRepository'

/** An Assistant-suggested tracking change. It takes effect only when the user confirms it (ADR 0014). */
export interface TrackingProposal {
  id: string
  stop: boolean
  taskTypes: { id: number; path: string }[]
  blockName: string | null
  /** Start (track) or end (stop); null means the confirmation instant. */
  at: number | null
  proposedAt: number
  expiresAt: number
  zone?: string
  change?: TrackingChange
}

/** Reject malformed proposals before they can become confirmable. */
export function parseTrackingProposal(data: Record<string, unknown>): TrackingProposal {
  const action = data.action
  const v2 = data.schema_version === 2
  if ((!v2 && data.schema_version !== 1) || !isTrackingAction(action) || (!v2 && action !== 'track' && action !== 'stop'))
    throw new Error('Unsupported tracking proposal')
  if (!Array.isArray(data.task_types)) throw new Error('Invalid tracking proposal')
  const taskTypes = data.task_types.map(parseTrackingType)
  const [min, max] = action === 'track' || action === 'backfill' ? [1, 4] : action === 'edit' || action === 'split' ? [0, 1] : [0, 0]
  if (taskTypes.length < min || taskTypes.length > max || typeof data.proposal_id !== 'string' || !data.proposal_id.trim()
    || (data.block_name != null && typeof data.block_name !== 'string')) throw new Error('Invalid tracking proposal')
  return {
    id: data.proposal_id, stop: action === 'stop', taskTypes, blockName: data.block_name ?? null,
    at: data.at == null ? null : Date.parse(trackingInstant(data.at)), proposedAt: Date.parse(trackingInstant(data.proposed_at)),
    expiresAt: Date.parse(trackingInstant(data.expires_at)),
    zone: typeof data.reporting_timezone === 'string' ? data.reporting_timezone : undefined,
    change: v2 ? parseTrackingChange(data, action, taskTypes) : undefined,
  }
}

export type ProposalAction = 'Start' | 'Switch' | 'Stop' | 'Count toward plan' | 'Record' | 'Edit' | 'Delete' | 'Split'
export const actionProgress: Record<ProposalAction, string> = {
  Start: 'Starting…', Switch: 'Switching…', Stop: 'Stopping…',
  'Count toward plan': 'Linking…', Record: 'Recording…', Edit: 'Saving…', Delete: 'Deleting…', Split: 'Splitting…',
}

/** What a pending card shows, computed from local tracking state each time it changes. */
export interface ProposalView {
  action: ProposalAction
  title: string | null
  invalid: string | null
  impact: string[]
  /** Earlier recorded time is replaced or unrecorded time filled. */
  reachesBack: boolean
}

export function clockLabel(at: number, zone: string) {
  return new Intl.DateTimeFormat('en-GB', { timeZone: zone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(at))
}
export function spanLabel(ms: number) {
  const minutes = Math.max(0, Math.floor(ms / 60000))
  return minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60}m` : `${minutes}m`
}
export function elapsedClock(ms: number) {
  const s = Math.max(0, Math.floor(ms / 1000))
  return `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}

const identity = (record: ActualBlock) => blockIdentityText(record)
const proposedIdentity = (blockName: string | null, path: string, task?: { title: string } | null) =>
  blockIdentityText({ name: blockName, task_type: { name: path }, task })

const changedPlan = 'That Planned Block changed or was removed since the proposal.'
const changedTarget = 'This Actual Block changed since the proposal.'
const rangeLabel = (start: string, end: string | null, zone: string) => {
  const date = new Intl.DateTimeFormat(undefined, { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' })
  return date.format(new Date(start)) + ' to ' + (end ? date.format(new Date(end)) : 'now')
}
function changeView(action: ProposalAction, title: string | null, invalid: string | null, impact: string[] = []): ProposalView {
  return { action, title, invalid, impact, reachesBack: false }
}

function linkLines(p: TrackingProposal, zone: string) {
  const { plan, task } = p.change ?? {}
  return [
    ...(plan ? ['Planned Block ' + rangeLabel(plan.start, plan.end, zone)] : []),
    ...(task ? ['Linked to ' + task.title] : []),
  ]
}

function overlaps(snapshot: ActivitySnapshot, start: string, end: string | null, except?: number) {
  return snapshot.records.some(record => record.id !== except &&
    Date.parse(start) < (record.end_at ? Date.parse(record.end_at) : Infinity) &&
    Date.parse(record.start_at) < (end ? Date.parse(end) : Infinity))
}

function deriveRecordedChange(p: TrackingProposal, chosen: number | null, snapshot: ActivitySnapshot, now: number, zone: string): ProposalView {
  const change = p.change!
  if (change.action === 'backfill') {
    const type = p.taskTypes.find(type => type.id === (chosen ?? (p.taskTypes.length === 1 ? p.taskTypes[0].id : null)))
    if (!type) return changeView('Record', null, null)
    const title = proposedIdentity(p.blockName, type.path, change.task)
    const start = change.start!, end = change.end!
    const invalid = Date.parse(end) > now ? 'That time is in the future.'
      : change.plan && !localPlan(snapshot, change.plan) ? changedPlan
      : overlaps(snapshot, start, end) ? 'This interval overlaps an Actual Block.' : null
    return changeView('Record', title, invalid, [
      'Records ' + rangeLabel(start, end, zone), ...linkLines(p, zone), ...(change.note ? ['Adds a Supporting Note'] : []),
    ])
  }
  const target = change.target!
  const action = change.action === 'split' ? 'Split' : change.action === 'delete' ? 'Delete' : 'Edit'
  const record = localTarget(snapshot, target)
  const title = proposedIdentity(target.name, target.taskType.path, target.task)
  if (!record) return changeView(action, title, changedTarget)
  if (action === 'Split') {
    const at = change.splitAt!
    if (Date.parse(target.end!) > now) return changeView(action, title, 'That time is in the future.')
    if (!canSplit(record, at, now)) return changeView(action, title, 'The split time must be inside this Actual Block.')
    const remainder = proposedIdentity(p.blockName ?? target.name, p.taskTypes[0]?.path ?? target.taskType.path, change.task ?? target.task)
    return changeView(action, title, null, [
      title + ' · ' + rangeLabel(target.start, at, zone),
      remainder + ' · ' + rangeLabel(at, target.end, zone),
      ...(change.task ? ['Second interval linked to ' + change.task.title] : []),
    ])
  }
  if (action === 'Delete') return changeView(action, title, null, ['Deletes ' + rangeLabel(target.start, target.end, zone)])
  if ((!record.end_at && (change.start || change.end))) return changeView(action, title, 'Use Day to change the Current Activity interval.')
  const { start_at: start, end_at: end } = trackingEdit(p, record)
  const invalid = Date.parse(end ?? start!) > now ? 'That time is in the future.'
    : end && Date.parse(start!) >= Date.parse(end) ? 'Choose a positive time range.'
    : overlaps(snapshot, start!, end ?? null, record.id) ? 'This interval overlaps another Actual Block.' : null
  return changeView(action, title, invalid, [
    ...(change.start || change.end ? [rangeLabel(target.start, target.end, zone) + ' becomes ' + rangeLabel(start!, end ?? null, zone)] : []),
    ...p.taskTypes.map(type => 'Task Type becomes ' + type.path),
    ...(p.blockName != null ? ['Block Name becomes ' + p.blockName] : []),
    ...linkLines(p, zone),
    ...(change.note != null ? [change.appendNote ? 'Adds to the Supporting Note' : 'Replaces the Supporting Note'] : []),
    ...(change.clear.includes('block_name') ? ['Clears the Block Name'] : []),
    ...(change.clear.includes('note') ? ['Clears the Supporting Note'] : []),
  ])
}

/** A port of Android's `deriveProposal`: Start vs Switch is decided from the current activity, not by the Assistant. */
export function deriveProposal(p: TrackingProposal, chosen: number | null, snapshot: ActivitySnapshot, now: number, zone: string): ProposalView {
  if (p.change && !['track', 'stop'].includes(p.change.action)) return deriveRecordedChange(p, chosen, snapshot, now, zone)
  const running = snapshot.current
  if (p.stop) {
    const at = p.at ?? now
    if (!running) return { action: 'Stop', title: 'Stop tracking', invalid: 'Nothing is being tracked.', impact: [], reachesBack: false }
    const start = Date.parse(running.start_at)
    if (at > now) return changeView('Stop', `Stop ${identity(running)}`, 'That time is in the future.')
    if (at < start) return { action: 'Stop', title: `Stop ${identity(running)}`,
      invalid: `${identity(running)} started at ${clockLabel(start, zone)}, after ${clockLabel(at, zone)}.`, impact: [], reachesBack: false }
    return { action: 'Stop', title: `Stop ${identity(running)}`, invalid: null,
      impact: [`${identity(running)} ends at ${clockLabel(at, zone)} · ${spanLabel(at - start)}`], reachesBack: false }
  }
  const action: ProposalAction = running ? 'Switch' : 'Start'
  const type = p.taskTypes.find(t => t.id === (chosen ?? (p.taskTypes.length === 1 ? p.taskTypes[0].id : null)))
  if (!type) return { action, title: null, invalid: null, impact: [], reachesBack: false }
  const title = proposedIdentity(p.blockName, type.path, p.change?.task)
  const plan = p.change?.plan
  const selectedPlan = plan && localPlan(snapshot, plan)
  if (plan && (!selectedPlan || Date.parse(selectedPlan.end_at) <= now)) return changeView(action, title, changedPlan)
  const runningStart = running ? Date.parse(running.start_at) : 0
  if (selectedPlan && running && running.task_type_id === selectedPlan.task_type_id && running.task_id === selectedPlan.task_id && (p.at == null || p.at >= runningStart)) {
    return changeView('Count toward plan', title,
      running.planned_block_id === selectedPlan.id ? 'This activity already counts toward the Planned Block.' : null, linkLines(p, zone))
  }
  const sameActivity = !!running && running.task_type_id === type.id && (p.blockName == null || p.blockName === running.name)
    && (!p.change || (running.task_id ?? null) === (p.change.task?.id ?? null))
  if (sameActivity && (p.at == null || p.at >= runningStart))
    return { action, title, invalid: `You're already tracking ${identity(running!)}.`, impact: [], reachesBack: false }
  if (p.at != null && p.at > now) return { action, title, invalid: 'That time is in the future.', impact: [], reachesBack: false }
  if (p.at != null && (running == null ? !snapshot.start_history_ready : p.at < runningStart && !snapshot.switch_history_ready))
    return { action, title, invalid: `This server can't ${action.toLowerCase()} from an earlier time.`, impact: [], reachesBack: false }
  const at = p.at ?? now
  const end = (record: ActualBlock) => record.end_at ? Date.parse(record.end_at) : now
  // A running record is affected even by a switch "from now": it ends at that instant.
  const affected = snapshot.records.filter(r => end(r) > at || (r.end_at == null && at >= now))
  const impact = affected.map(r => Date.parse(r.start_at) >= at ? `${identity(r)} replaced entirely` : `${identity(r)} ends at ${clockLabel(at, zone)}`)
  const covered = affected.reduce((sum, r) => sum + Math.floor((Math.max(at, end(r)) - Math.max(at, Date.parse(r.start_at))) / 60000), 0)
  const gap = Math.floor((now - at) / 60000) - covered
  if (p.at != null && gap > 0) impact.push(`${gap} min of unrecorded time filled`)
  if (!impact.length) impact.push(`Starts at ${clockLabel(at, zone)}`)
  const reachesBack = p.at != null && p.at < now && (running == null || p.at < runningStart || affected.some(r => r.id !== running.id) || gap > 0)
  return { action, title, invalid: null, impact: [...impact, ...linkLines(p, zone)], reachesBack }
}

/** What an applied card shows: the followed block while it runs, then its final range. */
export function appliedLine(record: ActualBlock | null, stopped: boolean, now: number, zone: string) {
  if (!record) return 'Applied · since replaced'
  const start = Date.parse(record.start_at)
  const end = record.end_at ? Date.parse(record.end_at) : null
  if (stopped) return `Stopped at ${clockLabel(end ?? now, zone)}`
  if (end == null) return `Tracking since ${clockLabel(start, zone)} · ${spanLabel(now - start)}`
  return `${clockLabel(start, zone)}–${clockLabel(end, zone)} · ${spanLabel(end - start)}`
}
