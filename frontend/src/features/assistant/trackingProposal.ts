import type { ActualBlock } from '../../lib/api'
import { blockIdentityText } from '../../lib/blockIdentity'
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
}

const instant = (value: unknown) => {
  if (typeof value !== 'string') throw new Error('Invalid proposal time')
  const parsed = Date.parse(value)
  if (!Number.isFinite(parsed)) throw new Error('Invalid proposal time')
  return parsed
}

/** Mirrors Android's strict parse: malformed proposals interrupt the response rather than render. */
export function parseTrackingProposal(data: Record<string, unknown>): TrackingProposal {
  if (data.schema_version !== 1) throw new Error('Unsupported tracking proposal')
  const action = data.action
  if (action !== 'track' && action !== 'stop') throw new Error('Unsupported tracking proposal')
  if (!Array.isArray(data.task_types)) throw new Error('Invalid tracking proposal')
  const taskTypes = data.task_types.map(row => {
    const { id, path } = row as { id: unknown; path: unknown }
    if (typeof id !== 'number' || !Number.isInteger(id) || typeof path !== 'string') throw new Error('Invalid tracking proposal')
    return { id, path }
  })
  if (action === 'track' ? taskTypes.length < 1 || taskTypes.length > 4 : taskTypes.length !== 0) throw new Error('Invalid tracking proposal')
  if (typeof data.proposal_id !== 'string' || !data.proposal_id.trim()) throw new Error('Invalid tracking proposal')
  const blockName = data.block_name == null ? null : String(data.block_name)
  return { id: data.proposal_id, stop: action === 'stop', taskTypes, blockName,
    at: data.at == null ? null : instant(data.at), proposedAt: instant(data.proposed_at), expiresAt: instant(data.expires_at) }
}

export type ProposalAction = 'Start' | 'Switch' | 'Stop'
export const actionProgress: Record<ProposalAction, string> = { Start: 'Starting…', Switch: 'Switching…', Stop: 'Stopping…' }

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
const proposedIdentity = (blockName: string | null, path: string) => blockIdentityText({ name: blockName, task_type: { name: path } })

/** A port of Android's `deriveProposal`: Start vs Switch is decided from the current activity, not by the Assistant. */
export function deriveProposal(p: TrackingProposal, chosen: number | null, snapshot: ActivitySnapshot, now: number, zone: string): ProposalView {
  const running = snapshot.current
  if (p.stop) {
    const at = p.at ?? now
    if (!running) return { action: 'Stop', title: 'Stop tracking', invalid: 'Nothing is being tracked.', impact: [], reachesBack: false }
    const start = Date.parse(running.start_at)
    if (at < start) return { action: 'Stop', title: `Stop ${identity(running)}`,
      invalid: `${identity(running)} started at ${clockLabel(start, zone)}, after ${clockLabel(at, zone)}.`, impact: [], reachesBack: false }
    return { action: 'Stop', title: `Stop ${identity(running)}`, invalid: null,
      impact: [`${identity(running)} ends at ${clockLabel(at, zone)} · ${spanLabel(at - start)}`], reachesBack: false }
  }
  const action: ProposalAction = running ? 'Switch' : 'Start'
  const type = p.taskTypes.find(t => t.id === (chosen ?? (p.taskTypes.length === 1 ? p.taskTypes[0].id : null)))
  if (!type) return { action, title: null, invalid: null, impact: [], reachesBack: false }
  const title = proposedIdentity(p.blockName, type.path)
  const runningStart = running ? Date.parse(running.start_at) : 0
  const sameActivity = !!running && running.task_type_id === type.id && (p.blockName == null || p.blockName === running.name)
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
  return { action, title, invalid: null, impact, reachesBack }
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
