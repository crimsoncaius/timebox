import type { ActivityCorrection, ActivityRepository, ActivitySnapshot } from '../activity/activityRepository'
import type { ActualBlock } from '../../lib/api'
import type { ProposalAction, TrackingProposal } from './trackingProposal'

type TaskRef = { id: number; title: string }
type TypeRef = { id: number; path: string }
type BlockRef = { id: number; start: string; end: string | null; name: string | null; taskType: TypeRef; task: TaskRef | null }
type TrackingAction = 'track' | 'stop' | 'backfill' | 'edit' | 'split' | 'delete'
export type TrackingChange = {
  action: TrackingAction
  task: TaskRef | null
  plan: BlockRef | null
  target: BlockRef | null
  start: string | null
  end: string | null
  splitAt: string | null
  note: string | null
  appendNote: boolean
  clear: string[]
}

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Invalid Tracking Proposal.')
  return value as Record<string, unknown>
}

function positiveId(value: unknown): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value <= 0) throw new Error('Invalid Tracking Proposal identity.')
  return value
}

function text(value: unknown): string {
  if (typeof value !== 'string') throw new Error('Invalid Tracking Proposal text.')
  return value
}

export function parseTrackingType(value: unknown): TypeRef {
  const row = object(value)
  return { id: positiveId(row.id), path: text(row.path) }
}

function parseTask(value: unknown): TaskRef | null {
  if (value == null) return null
  const row = object(value)
  return { id: positiveId(row.id), title: text(row.title) }
}

export function trackingInstant(value: unknown): string {
  const at = text(value)
  if (!Number.isFinite(Date.parse(at))) throw new Error('Invalid Tracking Proposal time.')
  return at
}

function parseBlock(value: unknown): BlockRef | null {
  if (value == null) return null
  const row = object(value)
  return {
    id: positiveId(row.id), start: trackingInstant(row.start_at), end: row.end_at == null ? null : trackingInstant(row.end_at),
    name: row.name == null ? null : text(row.name), taskType: parseTrackingType(row.task_type), task: parseTask(row.task),
  }
}

export function isTrackingAction(action: unknown): action is TrackingAction {
  return action === 'track' || action === 'stop' || action === 'backfill' || action === 'edit' || action === 'split' || action === 'delete'
}

export function parseTrackingChange(data: Record<string, unknown>, action: TrackingAction, types: TypeRef[]): TrackingChange {
  const plan = parseBlock(data.planned_block)
  const target = parseBlock(data.target)
  const start = data.start == null ? null : trackingInstant(data.start)
  const end = data.end == null ? null : trackingInstant(data.end)
  const splitAt = action === 'split' ? trackingInstant(data.at) : null
  const note = data.note == null ? null : text(data.note)
  const clear = data.clear ?? []
  if ((target != null) !== ['edit', 'split', 'delete'].includes(action) ||
    (plan && (!plan.end || !['track', 'backfill'].includes(action) || types.length !== 1 || types[0].id !== plan.taskType.id)) ||
    (action === 'backfill' && (!start || !end || Date.parse(start) >= Date.parse(end))) ||
    (action === 'split' && !target?.end) ||
    (action === 'delete' && !target?.end) ||
    (note == null ? data.note_mode != null : data.note_mode !== 'replace' && (action !== 'edit' || data.note_mode !== 'append')) ||
    !Array.isArray(clear) || (clear.length > 0 && (action !== 'edit' || !clear.every(field => field === 'block_name' || field === 'note'))))
    throw new Error('Invalid Tracking Proposal change.')
  return { action, plan, target, start, end, splitAt, task: parseTask(data.task), note, appendNote: data.note_mode === 'append', clear }
}

// Date parses milliseconds. Retain the remaining fractional digits when comparing journal records.
const fraction = (at: string) => (at.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3, 6)
const sameTime = (a: string | null, b: string | null) =>
  a == null || b == null ? a === b : Date.parse(a) === Date.parse(b) && fraction(a) === fraction(b)

function matchesBlock(row: {
  id: number; start_at: string; end_at: string | null; task_type_id: number; task_id: number | null; name?: string | null
}, block: BlockRef) {
  return row.id === block.id && sameTime(row.start_at, block.start) && sameTime(row.end_at, block.end)
    && row.task_type_id === block.taskType.id && (row.task_id ?? null) === (block.task?.id ?? null) && (row.name ?? null) === block.name
}

export const localTarget = (snapshot: ActivitySnapshot, target: BlockRef) => snapshot.records.find(record => matchesBlock(record, target))
export const localPlan = (snapshot: ActivitySnapshot, plan: BlockRef) => snapshot.plans?.find(record => matchesBlock(record, plan))
export const activitySource = (snapshot: ActivitySnapshot, record: ActualBlock) => snapshot.provenance?.[record.id] ?? `baseline:${record.id}`

export function canSplit(record: ActualBlock, at: string, now: number) {
  return !!record.end_at && Date.parse(record.start_at) < Date.parse(at) && Date.parse(at) < Date.parse(record.end_at) && Date.parse(record.end_at) <= now
}

export function trackingEdit(p: TrackingProposal, record: ActualBlock): ActivityCorrection {
  const change = p.change!
  return {
    start_at: change.start ?? record.start_at,
    end_at: change.end ?? record.end_at ?? undefined,
    task_type_id: p.taskTypes[0]?.id ?? record.task_type_id,
    task_id: change.task?.id ?? record.task_id,
    name: change.clear.includes('block_name') ? null : p.blockName ?? record.name,
    note: change.clear.includes('note') ? null : change.note == null ? record.note
      : change.appendNote && record.note?.trim() ? record.note + '\n' + change.note : change.note,
  }
}

/** Recheck the same local observations under the journal's lock before writing. */
export async function applyTrackingChange(repository: ActivityRepository, p: TrackingProposal, snapshot: ActivitySnapshot,
  action: ProposalAction, typeId: number | null, onOperation: (id: string) => void) {
  const change = p.change!
  const plan = change.plan ? localPlan(snapshot, change.plan) : undefined
  const target = change.target ? localTarget(snapshot, change.target) : undefined
  const running = snapshot.current
  const sameTarget = (latest: ActivitySnapshot, live: ActualBlock) => !!target && activitySource(latest, live) === activitySource(snapshot, target)
    && live.note === target.note && (live.planned_block_id ?? null) === (target.planned_block_id ?? null)
  const guard = (latest: ActivitySnapshot) => {
    if (repository.now() >= p.expiresAt) return false
    if (change.plan) {
      const live = localPlan(latest, change.plan)
      if (!live || live.note !== plan?.note || (change.action === 'track' && Date.parse(live.end_at) <= repository.now())) return false
    }
    if (change.target) {
      const live = localTarget(latest, change.target)
      if (!live || !sameTarget(latest, live)) return false
    }
    return true
  }
  const options = { guard, assistantProposalId: p.id }
  const at = p.at == null ? undefined : new Date(p.at).toISOString()
  switch (action) {
    case 'Start':
    case 'Switch':
      return repository.command(action === 'Start' ? 'start' : 'switch', typeId ?? undefined, p.blockName ?? plan?.name ?? undefined,
        false, { task_id: change.task?.id ?? null, planned_block_id: plan?.id, note: plan?.note },
        { at, targetId: running?.id ?? null }, onOperation, options)
    case 'Stop':
      return repository.command('stop', undefined, undefined, false, undefined, { at, targetId: running?.id ?? null }, onOperation, options)
    case 'Count toward plan':
      return !!plan && repository.countTowardPlan(plan, latest => guard(latest) && latest.current?.id === running?.id && latest.current?.start_at === running?.start_at, p.id)
    case 'Record':
      return repository.correct('add', null, {
        start_at: change.start!, end_at: change.end!, name: p.blockName,
        task_type_id: typeId!, task_id: change.task?.id ?? null, note: change.note, planned_block_id: plan?.id,
      }, { ...options, onOperation })
    case 'Edit':
    case 'Delete':
      return !!target && repository.correct(action === 'Edit' ? 'edit' : 'delete', target.id,
        action === 'Edit' ? trackingEdit(p, target) : {}, { ...options, allowRunningEdit: !target.end_at })
    case 'Split': {
      const at = change.splitAt!
      if (!target) return false
      const shortened = await repository.correct('edit', target.id, { end_at: at }, {
        guard: latest => guard(latest) && canSplit(target, at, repository.now()),
        assistantProposalId: p.id,
      })
      if (!shortened) return false
      const remainder = await repository.correct('add', null, {
        start_at: at, end_at: target.end_at!, task_type_id: typeId ?? target.task_type_id,
        task_id: change.task?.id ?? target.task_id, name: p.blockName ?? target.name,
      }, { guard: latest => latest.records.some(record => sameTarget(latest, record) &&
        matchesBlock(record, { ...change.target!, id: record.id, end: at })), assistantProposalId: p.id })
      return remainder ? true : 'partial'
    }
  }
}
