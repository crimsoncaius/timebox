import { plannerKey, plannerSession } from '../../lib/plannerSession'
import { ApiHttpError, fetchJson, isWriteRejection } from '../../lib/api/client'
import type { ActualBlock, TaskType } from '../../lib/api'
import { errorMessage } from '../../lib/errors'
import { instantMicroseconds as instant } from '../../lib/time'
import { quickTrackingKind, type QuickInterpretation } from './quickTracking'
import { isSameRunningActual } from './saveRunningActual'

export interface ActivityPlan {
  task_title?: string | null
  id: number; task_type_id: number; task_id: number | null; name: string | null; note: string | null; start_at: string; end_at: string
}
// A Current Activity that already matches its Planned Block can count toward it without switching.
export const matchesPlan = (current: Pick<ActualBlock, 'task_type_id' | 'task_id'>, plan: ActivityPlan) =>
  current.task_type_id === plan.task_type_id && (current.task_id ?? null) === (plan.task_id ?? null)
export interface ActivitySelection { task_type_path?: string; task_id?: number | null; planned_block_id?: number | null; note?: string | null }
export interface CheckInState {
  enabled: boolean; threshold_minutes: number; generation: string; rearm: number; armed_at: string | null; active_at?: string | null
  question: { id: string; created_at: string; candidate_device?: string; candidate_operation_id?: string; delivery: { device_id: string; operation_id: string; at: string; dismissed: boolean } | null } | null
}
export interface CheckInEvent {
  action: 'candidate' | 'observe' | 'confirm' | 'delivery' | 'notification_dismiss'
  generation?: string; rearm?: number; question_id?: string; enabled?: boolean; threshold_minutes?: number
  capability?: 'supported' | 'unsupported' | 'approximate'; permission?: 'granted' | 'denied' | 'prompt' | 'unavailable'
  observed?: 'active' | 'idle' | 'locked' | 'unknown'; coverage_start?: string; coverage_end?: string
}
export interface ActivitySnapshot {
  plan_now_revision?: string | null
  plan_now_undo?: string | null
  check_in?: CheckInState
  protocol: 'activity-online-v1'; cursor: number; server_at: string; reporting_timezone: string
  current: ActualBlock | null; records: ActualBlock[]; provenance?: Record<string, string>; task_types?: TaskType[]
  reporting_timezone_initialized?: boolean
  plans?: ActivityPlan[]
  offline_ready?: boolean
  switch_history_ready?: boolean
  start_history_ready?: boolean
  operation_outcomes?: Record<string, { device_id: string; outcome: string; superseded_by?: string }>
  coverage?: { start: string; end: string | null; record_id: number | null; order: [string, string, number, string] }[]
  acknowledgement?: { operation_id: string; outcome: string } | null
}
export interface PlanNowRequest {
  operation_id: string; revision: string; current_id: number | null; effective_at: string
  minutes: number; task_type_path?: string; task_type_id?: number; task_id: number | null; name: string | null; replace_plan_ids: number[]
}
export type ActivityCorrection = Partial<Pick<ActualBlock, 'start_at' | 'task_type_id' | 'task_id' | 'name' | 'note'>> & { task_type_path?: string; end_at?: string; planned_block_id?: number | null }
type ActivityGuard = (snapshot: ActivitySnapshot) => boolean
type CorrectionOptions = {
  guard: ActivityGuard; onOperation?: (id: string) => void; allowRunningEdit?: boolean; assistantProposalId?: string
  expectedRecording?: ActualBlock
}

// The other tab may have committed between React's last render and our
// storage lock. Rebase a sparse edit only if the fields it changes still match.
const recordingChanged = 'This recording changed. Review the saved values before trying again.'
function recordingNeedsSave(current: ActualBlock | undefined, observed: ActualBlock, patch: ActivityCorrection | null) {
  if (!current?.end_at || !observed.end_at || current.id !== observed.id ||
    current.task_id !== observed.task_id || current.planned_block_id !== observed.planned_block_id) {
    throw new Error(recordingChanged)
  }
  // Deletion checks every field. A draft already saved in another tab is a no-op.
  let changed = !patch
  for (const field of ['start_at', 'end_at', 'name', 'note', 'task_type_id'] as const) {
    if (patch && patch[field] === undefined) continue
    const matches = (other: ActivityCorrection | ActualBlock) =>
      (field === 'start_at' || field === 'end_at') && other[field]
        ? instant(current[field]!) === instant(other[field])
        : (current[field] ?? null) === (other[field] ?? null)
    if (patch && matches(patch)) continue
    if (!matches(observed)) throw new Error(recordingChanged)
    changed = true
  }
  return changed
}

interface Command {
  operation_id: string; device_id: string; sequence: number; action_at: string
  calibration: { server_at: string; offset_ms: number }; base_cursor: number
  effective: { mode: 'server_now' | 'instant' | 'range'; at?: string; end?: string }; target_id: number | null
  selection_snapshot?: boolean; task_id?: number | null; planned_block_id?: number | null; note?: string | null
  current_note_only?: boolean; clear_fields?: ['note']
  stop_if_unchanged?: boolean
  expected_recording?: {
    end_at: string; updated_at: string; reporting_timezone: string
    task_id: number | null; planned_block_id: number | null
  }
  undo_operation_id?: string
  quick_tracking_id?: string
  quick_journaled_at?: string
  assistant_proposal_id?: string
  predecessor_id?: string; kind: 'start' | 'switch' | 'stop' | 'add' | 'edit' | 'delete' | 'check_in' | 'undo_switch'; check_in?: CheckInEvent; target_source?: string; target_start_at?: string; task_type_path?: string; task_type_id?: number; name?: string | null
}
interface SwitchRestore { start: string; end?: string; records: ActualBlock[]; provenance: Record<string, string> }
export interface ActivitySwitchUndo { operationId: string; name: string; at: string; planChange?: boolean; quickLabel?: string; quickType?: TaskType }
function affectedRecords(snapshot: ActivitySnapshot, start: string, end?: string) {
  return snapshot.records.filter(row => (!end || Date.parse(row.start_at) < Date.parse(end)) && (!row.end_at || Date.parse(row.end_at) > Date.parse(start)))
}
function quickScope(snapshot: ActivitySnapshot, result: QuickInterpretation) {
  // An unrelated earlier edit is harmless. Include the owners of empty
  // time as a Stop or Undo may leave the same visible records.
  if (!result.effective_at || result.effective_end != null) return JSON.stringify(snapshot.records)
  const start = instant(result.effective_at)
  return JSON.stringify([
    snapshot.records.filter(row => !row.end_at || instant(row.end_at) > start),
    snapshot.coverage?.filter(piece => !piece.end || instant(piece.end) > start),
  ])
}
const unresolvedType = 0
function switchScope(snapshot: ActivitySnapshot, { start, end }: SwitchRestore) {
  return JSON.stringify(affectedRecords(snapshot, start, end).map(r => [
    snapshot.provenance?.[r.id] ?? `baseline:${r.id}`, Date.parse(r.start_at), r.end_at ? Date.parse(r.end_at) : null,
    r.task_type_id, r.task_id ?? null, r.planned_block_id ?? null, r.name ?? null, r.note ?? null,
  ]))
}
// A Block Name or new path has no Task Type ID until the server saves it. Take
// the resolved ID only while that same operation still owns the time, so a
// later correction keeps failing the exact comparison.
function settleTypes(undo: { fingerprint: string }, confirmed: ActivitySnapshot | null) {
  const rows: unknown[][] = JSON.parse(undo.fingerprint)
  for (const row of rows) {
    if (row[3] !== unresolvedType) continue
    const saved = confirmed?.records.find(r => confirmed.provenance?.[r.id] === row[0])
    if (saved && confirmed?.coverage?.find(piece => piece.record_id === saved.id)?.order[3] === row[0]) row[3] = saved.task_type_id
  }
  undo.fingerprint = JSON.stringify(rows)
}
export interface CheckInPreferences { enabled: boolean; thresholdMinutes: number }
interface Journal {
  planNow?: PlanNowRequest | null
  planUndoPending?: string | null
  undoRestorations?: Record<string, SwitchRestore>
  notificationAttempts?: string[]
  checkInPreferences?: CheckInPreferences
  device: string; sequence: number; lastAction: number; pending: Command | null
  outbox: Command[]; rejected?: Command[] | Command | null; snapshot: ActivitySnapshot | null
  calibration?: Command['calibration']
}

// Only closed ranges can be skipped. A bounded Quick Tracking Undo names the
// running block before Undo, even when the Stop only names its predecessor.
function independentStop(journal: Journal, snapshot: ActivitySnapshot | null): Command | undefined {
  const index = journal.outbox.findIndex(c => c.kind === 'stop')
  if (index <= 0) return
  const stop = journal.outbox[index]
  if (stop.device_id !== journal.device || stop.effective.mode !== 'instant' || !stop.effective.at) return
  const before = journal.outbox.slice(0, index)
  const undo = before.findLast(c => c.kind === 'undo_switch')
  if (stop.predecessor_id !== undo?.operation_id || (undo && stop.target_id != null)) return
  const target = undo ? undo.target_id : stop.target_id
  if (!target || target < 0 || (snapshot && snapshot.current?.id !== target)) return
  if (journal.snapshot?.current && !isSameRunningActual(snapshot?.current, journal.snapshot.current)) return
  const at = instant(stop.effective.at)
  for (const command of before) {
    if (command.device_id !== stop.device_id || command.sequence >= stop.sequence) return
    // Automatic check-ins can land between two offline user actions.
    if (command.kind === 'check_in' && command !== before[0]) continue
    if (command.kind === 'undo_switch') {
      const end = journal.undoRestorations?.[command.operation_id]?.end
      if (!end || instant(end) > at || command.target_id !== target || command.base_cursor !== stop.base_cursor) return
    } else if (!['add', 'edit', 'delete'].includes(command.kind) || command.target_id === target ||
      command.effective.mode !== 'range' || !command.effective.end || instant(command.effective.end) > at) return
  }
  return { ...stop, target_id: target, predecessor_id: undefined, stop_if_unchanged: true }
}
const storageKey = plannerKey(`timebox.activity.online.v1:${import.meta.env.VITE_API_BASE_URL ?? '/api'}`)
const session = plannerSession()
session?.signal.addEventListener('abort', () => {
  const raw = localStorage.getItem(storageKey)
  if (!raw) return
  const journal: Journal = JSON.parse(raw)
  journal.snapshot = null
  delete journal.undoRestorations
  delete journal.notificationAttempts
  localStorage.setItem(storageKey, JSON.stringify(journal))
}, { once: true })
type Exclusive = <T>(work: () => Promise<T>) => Promise<T>
const browserExclusive: Exclusive = (work) => {
  if (!navigator.locks) return Promise.reject(new Error('Activity tracking requires browser storage locks. Open localhost or HTTPS.'))
  return navigator.locks.request(storageKey, work)
}
export class ActivityRepository {
  private switchListeners = new Set<(undo: ActivitySwitchUndo) => void>()
  subscribeSwitch = (listener: (undo: ActivitySwitchUndo) => void) => { this.switchListeners.add(listener); return () => { this.switchListeners.delete(listener) } }
  private undoneListeners = new Set<(operationId: string) => void>()
  /** Undo means the change never happened; Assistant Tracking Proposals return to pending. */
  subscribeUndone = (listener: (operationId: string) => void) => { this.undoneListeners.add(listener); return () => { this.undoneListeners.delete(listener) } }
  private undoRejectedListeners = new Set<(message: string) => void>()
  /** Undo is queued before it syncs, so a refusal can arrive after its notice closed. */
  subscribeUndoRejected = (listener: (message: string) => void) => { this.undoRejectedListeners.add(listener); return () => { this.undoRejectedListeners.delete(listener) } }
  private undoRejected: 'read' | 'known' | null = null
  private typeAttempt: { requestId: string; operationId: string; typeId: number; unconfirmed: boolean } | null = null
  private switchUndo: (ActivitySwitchUndo & { restore: SwitchRestore; fingerprint: string }) | null = null
  bootstrappedThisRun = false
  private startListeners = new Set<() => void>()
  subscribeTrackingStart = (listener: () => void) => { this.startListeners.add(listener); return () => { this.startListeners.delete(listener) } }
  private listeners = new Set<() => void>()
  private journal: Journal = { device: crypto.randomUUID(), sequence: 0, lastAction: 0, pending: null, outbox: [], snapshot: null }
  private anchor: { server: number; monotonic: number } | null = null
  private offline = false
  private storageError: string | null = null
  private feedback: string | null = null
  state: { snapshot: ActivitySnapshot | null; pending: boolean; busy: boolean; error: string | null; offline: boolean; feedback?: string | null }
  private storage: Storage
  private exclusive: Exclusive
  constructor(storage: Storage, exclusive = browserExclusive) {
    this.storage = storage
    this.exclusive = exclusive
    try { this.journal = this.readJournal() } catch { this.storageError = 'Activity storage is unavailable. Recording has not started.' }
    this.state = { snapshot: this.project(), pending: this.journal.outbox.length > 0 || !!this.journal.planNow || !!this.journal.planUndoPending, busy: false, error: this.storageError, offline: false, feedback: this.feedback }
    window.addEventListener('storage', event => { if (event.key === storageKey || event.key === null) this.followCheckInPreferences() })
  }
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener) } }
  getSnapshot = () => this.state
  recoveryData = () => this.journal.rejected ? JSON.stringify(this.journal.rejected, null, 2) : ''
  private rejectPending(latest?: ActivitySnapshot | null) {
    const snapshot = latest ?? this.journal.snapshot
    const stop = independentStop(this.journal, snapshot)
    if (this.journal.outbox.some(command => command.kind === 'undo_switch')) this.undoRejected = latest ? 'known' : 'read'
    const previous = this.journal.rejected
    const rejected = [...(Array.isArray(previous) ? previous : previous ? [previous] : []),
      ...this.journal.outbox.filter(command => command.operation_id !== stop?.operation_id)]
    this.save({ ...this.journal, snapshot, rejected, undoRestorations: {}, outbox: stop ? [stop] : [] })
    return !!stop
  }
  now = () => this.anchor ? this.anchor.server + performance.now() - this.anchor.monotonic : Date.now() + (this.journal.calibration?.offset_ms ?? 0)
  private project(): ActivitySnapshot | null {
    if (!this.journal.snapshot) return null
    const snapshot = { ...this.journal.snapshot, records: [...this.journal.snapshot.records] }
    for (const command of this.journal.outbox) {
      if (!snapshot.check_in) continue
      const event = command.check_in
      if (event?.action === 'observe' && event.observed === 'active' && event.generation === snapshot.check_in.generation && ['supported', 'approximate'].includes(event.capability ?? '') && event.permission === 'granted' && event.coverage_start && event.coverage_end && Date.parse(event.coverage_start) <= Date.parse(event.coverage_end) && Date.parse(event.coverage_end) <= this.now() + 5000) snapshot.check_in = { ...snapshot.check_in, active_at: new Date(Math.max(Date.parse(event.coverage_end), snapshot.check_in.active_at ? Date.parse(snapshot.check_in.active_at) : 0)).toISOString() }
      const prompt = snapshot.check_in
      if (event?.action === 'candidate' && event.generation === prompt.generation && event.rearm === prompt.rearm && !prompt.question && event.enabled !== false && ['supported', 'approximate'].includes(event.capability ?? '') && event.permission === 'granted' && ['idle', 'locked'].includes(event.observed ?? '') && event.coverage_start && event.coverage_end && Date.parse(event.coverage_end) <= this.now() + 5000 && prompt.armed_at) {
        const start = Math.max(Date.parse(event.coverage_start), Date.parse(prompt.armed_at), prompt.active_at ? Date.parse(prompt.active_at) : 0)
        if (Date.parse(event.coverage_end) - start >= (event.threshold_minutes ?? 60) * 60000) snapshot.check_in = { ...prompt, question: { id: `${prompt.generation}:${prompt.rearm}`, created_at: command.action_at, candidate_device: command.device_id, candidate_operation_id: command.operation_id, delivery: null } }
      }
      if (event?.action === 'confirm' && event.question_id === snapshot.check_in.question?.id) snapshot.check_in = { ...snapshot.check_in, question: null, rearm: snapshot.check_in.rearm + 1, armed_at: command.action_at }
      if (['start', 'switch', 'stop', 'undo_switch'].includes(command.kind)) snapshot.check_in = { ...snapshot.check_in, question: null, generation: `pending:${command.operation_id}`, rearm: 0, armed_at: command.action_at }
    }
    if (this.journal.outbox.length) return this.projectRanges(snapshot)
    return snapshot
  }
  private projectRanges(snapshot: ActivitySnapshot): ActivitySnapshot {
    const infinity = 8640000000000000000n
    const format = (value: bigint) => {
      const millis = value >= 0n ? value / 1000n : (value - 999n) / 1000n
      const remainder = value - millis * 1000n
      const date = new Date(Number(millis)).toISOString()
      return remainder === 0n ? date : date.replace('Z', `${String(remainder).padStart(3, '0')}Z`)
    }
    type Piece = { start: bigint; end: bigint; row: ActualBlock | null; order: [bigint, string, number, string] }
    const compare = (a: Piece['order'], b: Piece['order']) => {
      for (let i = 0; i < 4; i++) { if (a[i] < b[i]) return -1; if (a[i] > b[i]) return 1 }
      return 0
    }
    let pieces: Piece[] = (snapshot.coverage?.length ? snapshot.coverage : snapshot.records.map(r => ({ start: r.start_at, end: r.end_at, record_id: r.id, order: ['', '', 0, 'baseline'] as [string, string, number, string] }))).map(p => ({ start: instant(p.start), end: p.end ? instant(p.end) : infinity,
      row: snapshot.records.find(r => r.id === p.record_id) ?? null,
      order: [p.order[0] ? instant(p.order[0]) : -infinity, p.order[1], p.order[2], p.order[3]] }))
    for (const command of this.journal.outbox) {
      if (command.kind === 'check_in' || command.effective.mode === 'server_now') continue
      const at = command.effective.at!
      const start = instant(at)
      const end = command.effective.end ? instant(command.effective.end) : infinity
      const target = pieces.find(p => p.row && (command.target_source ? (snapshot.provenance?.[p.row.id] ?? `baseline:${p.row.id}`) === command.target_source && p.start === instant(command.target_start_at!) : p.row.id === command.target_id))?.row ?? pieces.find(p => p.row?.id === command.target_id)?.row
      const historical = command.effective.mode === 'range'
      const order: Piece['order'] = [instant(command.action_at), command.device_id, command.sequence, command.operation_id]
      if (command.current_note_only) {
        // An offline note can only change text on its original open piece.
        pieces = pieces.map(piece => piece.row && piece.row.id === command.target_id && piece.row.task_id == null &&
          piece.start === start && piece.end === infinity
          ? { ...piece, order, row: { ...piece.row, note: command.note ?? null, updated_at: command.action_at } }
          : piece)
        continue
      }
      if (command.kind === 'undo_switch') {
        const restore = this.journal.undoRestorations?.[command.operation_id]
        if (!restore) continue
        const from = instant(restore.start)
        const until = restore.end ? instant(restore.end) : infinity
        const boundaries = [...new Set([from, until, infinity, ...pieces.flatMap(p => [p.start, p.end]), ...restore.records.flatMap(r => [instant(r.start_at), r.end_at ? instant(r.end_at) : infinity])])].sort((a, b) => a < b ? -1 : a > b ? 1 : 0)
        pieces = boundaries.slice(0, -1).flatMap((a, i): Piece[] => {
          const old = pieces.find(p => p.start <= a && p.end > a)
          if (a >= from && a < until && (!old || compare(order, old.order) > 0)) return [{ start: a, end: boundaries[i + 1], order,
            row: restore.records.find(r => instant(r.start_at) <= a && (!r.end_at || instant(r.end_at) > a)) ?? null }]
          return old ? [{ ...old, start: a, end: boundaries[i + 1] }] : []
        })
        snapshot.provenance = { ...snapshot.provenance, ...restore.provenance }
        continue
      }
      // The finished editor sends only changed fields. As on the server, an
      // omitted field inherits its value and an explicit null clears it.
      const inherit = command.expected_recording ? target : undefined
      const { task_type_id: typeId = inherit?.task_type_id, task_id: taskId = inherit?.task_id,
        name = inherit?.name, note = inherit?.note } = command
      const type = snapshot.task_types?.find(t => t.id === typeId)
        ?? (inherit?.task_type_id === typeId ? inherit?.task_type : undefined)
        ?? { id: typeId ?? unresolvedType, name: 'unspecified', created_at: at, updated_at: at }
      const row: ActualBlock | null = ['stop', 'delete'].includes(command.kind) ? null : {
        ...target, id: command.kind === 'edit' ? target?.id ?? command.target_id! : -command.sequence,
        task_type_id: type.id, task_type: type, task_id: taskId ?? null,
        task: historical && (target?.task_id ?? null) === (taskId ?? null) ? target?.task ?? null : null,
        name: name ?? null, note: note ?? null,
        planned_block_id: command.kind === 'edit' && command.planned_block_id == null && target?.task_type_id === typeId && target?.task_id === taskId
          ? target?.planned_block_id ?? null : command.planned_block_id ?? null,
        start_at: at, end_at: historical ? command.effective.end! : null,
        created_at: target?.created_at ?? at, updated_at: command.action_at,
      }
      if (row) snapshot.provenance = { ...snapshot.provenance, [row.id]: (command.kind === 'edit') ? command.target_source! : command.operation_id }
      const oldStart = target ? instant(target.start_at) : start
      const oldEnd = target?.end_at ? instant(target.end_at) : end
      const boundaries = [...new Set([start, end, ...pieces.flatMap(p => [p.start, p.end])])].sort((a, b) => a < b ? -1 : a > b ? 1 : 0)
      if (boundaries.at(-1) !== infinity) boundaries.push(infinity)
      const next: Piece[] = []
      for (let i = 0; i < boundaries.length - 1; i++) {
        const a = boundaries[i], b = boundaries[i + 1]
        const previous = pieces.find(p => p.start <= a && p.end > a)
        const inRange = a >= start && a < end
        const removed = command.kind === 'edit' && a >= oldStart && a < oldEnd
        const winner = (inRange || removed) && (!previous || compare(order, previous.order) > 0) ? { row: inRange ? row : null, order } : previous
        if (winner) next.push({ start: a, end: b, row: winner.row, order: winner.order })
      }
      pieces = next
    }
    const merged: Piece[] = []
    for (const piece of pieces) {
      const previous = merged.at(-1)
      if (previous && previous.end === piece.start && previous.row?.id === piece.row?.id && compare(previous.order, piece.order) === 0) previous.end = piece.end
      else merged.push({ ...piece })
    }
    const records = merged.filter(p => p.row).map(p => ({ ...p.row!, start_at: instant(p.row!.start_at) === p.start ? p.row!.start_at : format(p.start), end_at: p.end === infinity ? null : p.row!.end_at && instant(p.row!.end_at) === p.end ? p.row!.end_at : format(p.end) }))
    return { ...snapshot, records, current: records.find(r => r.end_at === null) ?? null }
  }
  private publish(error: string | null = null, busy = false) {
    if (this.switchUndo) settleTypes(this.switchUndo, this.journal.snapshot)
    this.state = { snapshot: this.project(), pending: this.journal.outbox.length > 0 || !!this.journal.planNow || !!this.journal.planUndoPending, error, busy, offline: this.offline, feedback: this.feedback }
    this.listeners.forEach(listener => listener())
  }
  private readJournal(): Journal {
    const raw = this.storage.getItem(storageKey)
    if (!raw) return { device: crypto.randomUUID(), sequence: 0, lastAction: 0, pending: null, outbox: [], snapshot: null }
    const value = JSON.parse(raw) as Journal
    const outbox = value.outbox ?? (value.pending ? [value.pending] : [])
    // Preserve the entire dependent queue for recovery rather than projecting a retired command.
    if (outbox.some(command => String(command.kind) === 'describe')) {
      const previous = value.rejected
      const rejected = [...(Array.isArray(previous) ? previous : previous ? [previous] : []), ...outbox]
      const migrated = { ...value, outbox: [], pending: null, rejected }
      this.storage.setItem(storageKey, JSON.stringify(migrated))
      this.feedback = 'An obsolete activity change was rejected. Saved changes are available for recovery.'
      return migrated
    }
    return { ...value, outbox, pending: null }
  }
  private save(journal: Journal) {
    session?.signal.throwIfAborted()
    try { this.storage.setItem(storageKey, JSON.stringify(journal)) } catch { throw new Error('Activity storage failed. Change was not saved on this device.') }
    this.journal = journal
  }
  private newer(snapshot: ActivitySnapshot) {
    if (snapshot.protocol !== 'activity-online-v1') throw new Error('Incompatible activity server')
    const previous = this.journal.snapshot
    return !previous || snapshot.cursor > previous.cursor || (snapshot.cursor === previous.cursor && Date.parse(snapshot.server_at) >= Date.parse(previous.server_at))
  }
  dismissFeedback = () => { this.feedback = null; this.publish(this.state.error) }
  private noteReconciliation(snapshot: ActivitySnapshot) {
    if (!this.newer(snapshot)) return
    if (Object.entries(snapshot.operation_outcomes ?? {}).some(([id, result]) =>
      result.device_id === this.journal.device && result.outcome === 'superseded' && result.superseded_by !== 'assistant' &&
      (this.journal.snapshot?.operation_outcomes?.[id]?.outcome !== 'superseded' ||
        this.journal.snapshot.operation_outcomes[id].superseded_by === 'assistant'))) {
      this.feedback = 'A newer change on another device updated this time.'
    }
  }
  private async drain(localSaveId?: string) {
    await this.drainPlan()
    while (this.journal.outbox.length) {
      const command = this.journal.outbox[0]
      let response: ActivitySnapshot
      try { response = await fetchJson<ActivitySnapshot>('/activity/commands', { method: 'POST', body: JSON.stringify(command) }) }
      catch (error) {
        if (error instanceof ApiHttpError && (error.status === 422 || (command.current_note_only && error.status === 409))) {
          this.offline = false
          if (this.rejectPending() || command.stop_if_unchanged) continue
        } else {
          this.offline = true
          // A transport failure can leave an edit queued. Never treat a
          // rejection or an invalid acknowledgement as a confirmed save.
          if (localSaveId === command.operation_id && !(error instanceof ApiHttpError)) return
        }
        throw error
      }
      if (response.acknowledgement?.operation_id !== command.operation_id) throw new Error('Activity acknowledgement is missing')
      const outcome = response.acknowledgement.outcome
      if (!['applied', 'superseded', 'conflict'].includes(outcome)) throw new Error('Unknown activity acknowledgement')
      this.noteReconciliation(response)
      const snapshot = this.newer(response) ? response : this.journal.snapshot
      this.offline = false
      if (outcome === 'conflict' || (command.expected_recording && outcome === 'superseded')) {
        if (this.rejectPending(snapshot)) continue
        if (command.expected_recording) throw new Error(recordingChanged)
        throw new Error('Activity changed on another device. Pending changes were retained for review.')
      }
      // Receipt removal and canonical state advance are one durable write.
      this.save({ ...this.journal, snapshot, outbox: this.journal.outbox.slice(1),
        undoRestorations: Object.fromEntries(Object.entries(this.journal.undoRestorations ?? {}).filter(([id]) => id !== command.operation_id)) })
      if (command.current_note_only && (response.acknowledgement.outcome !== 'applied' || !response.current ||
        response.current.id !== command.target_id || response.current.start_at !== command.target_start_at ||
        response.current.task_id != null || response.current.end_at != null || response.current.note !== (command.note ?? null))) {
        throw new Error('The Current Activity changed. Reopen its notes to edit.')
      }
    }
  }
  private async drainPlan() {
    const body = this.journal.planNow
    const undo = this.journal.planUndoPending
    if (!body && !undo) return
    let response: ActivitySnapshot
    try {
      response = await fetchJson<ActivitySnapshot>(undo ? `/activity/plan-now/${undo}/undo` : '/activity/plan-now',
        { method: 'POST', ...(body ? { body: JSON.stringify(body) } : {}) })
    } catch (error) {
      if (error instanceof ApiHttpError && [409, 422].includes(error.status)) {
        this.save({ ...this.journal, planNow: null, planUndoPending: null })
        try {
          const snapshot = await fetchJson<ActivitySnapshot>('/activity')
          if (this.newer(snapshot)) this.save({ ...this.journal, snapshot })
        } catch { /* Keep the last confirmed snapshot if reconciliation is offline. */ }
      } else this.offline = true
      throw error
    }
    this.save({ ...this.journal, planNow: null, planUndoPending: null, snapshot: this.newer(response) ? response : this.journal.snapshot })
    this.offline = false
    this.switchUndo = null
    if (body && response.plan_now_undo) this.switchListeners.forEach(listener => listener({
      operationId: `plan:${body.operation_id}`, name: body.name || response.task_types?.find(t => t.id === body.task_type_id)?.name || 'activity', at: body.effective_at, planChange: true,
    }))
  }
  async planNow(body: PlanNowRequest) {
    try {
      await this.exclusive(async () => {
        this.journal = this.readJournal()
        if (this.storageError) throw new Error(this.storageError)
        if (this.offline || this.journal.outbox.length || this.journal.planNow || this.journal.planUndoPending) throw new Error('Connect and sync before changing the plan. Ordinary tracking remains available offline.')
        this.save({ ...this.journal, planNow: body })
        this.publish(null, true)
        await this.drainPlan()
        this.publish()
      })
      return true
    } catch (error) {
      this.publish(errorMessage(error, 'Could not confirm the plan. Retry to check whether it saved.'))
      return this.journal.planNow?.operation_id === body.operation_id
    }
  }
  async refresh() {
    try {
      await this.exclusive(async () => {
        if (this.storageError) throw new Error(this.storageError)
        this.journal = this.readJournal()
        // Replay before reading, avoiding a transient rollback of pending intent.
        await this.drain()
      })
      let snapshot: ActivitySnapshot
      try {
        snapshot = await fetchJson<ActivitySnapshot>('/activity')
        if (!session && snapshot.reporting_timezone_initialized === false) snapshot = await fetchJson<ActivitySnapshot>('/activity/reporting-timezone/initialize', { method: 'POST', body: JSON.stringify({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }) })
      } catch (error) { this.offline = true; throw error }
      await this.exclusive(async () => {
        this.journal = this.readJournal()
        this.offline = false
        if (this.newer(snapshot)) {
          this.noteReconciliation(snapshot)
          const server = Date.parse(snapshot.server_at)
          this.save({ ...this.journal, snapshot, calibration: { server_at: snapshot.server_at, offset_ms: server - Date.now() } })
          this.anchor = { server, monotonic: performance.now() }
        }
        this.bootstrappedThisRun = true
        this.publish()
      })
    } catch (error) {
      if (this.undoRejected === 'read') await this.readAfterRejectedUndo()
      this.publish(errorMessage(error, 'Could not refresh activity'))
    }
    if (this.undoRejected) {
      this.undoRejected = null
      const message = `Undo was not saved because the activity changed.${this.runningActivity()}`
      this.undoRejectedListeners.forEach(listener => listener(message))
    }
  }
  private async readAfterRejectedUndo() {
    try {
      const snapshot = await fetchJson<ActivitySnapshot>('/activity')
      await this.exclusive(async () => {
        this.journal = this.readJournal()
        if (this.newer(snapshot)) this.save({ ...this.journal, snapshot })
      })
    } catch { /* Keep the last confirmed snapshot. */ }
  }
  private runningActivity() {
    const current = this.project()?.current
    return current ? ` ${current.name || current.task_type.name} is running.` : ''
  }
  /** Pending changes to recorded time. Automatic check-ins never alter a recording. */
  hasPendingRecording = () => !!this.journal.planNow || !!this.journal.planUndoPending ||
    this.journal.outbox.some(command => command.kind !== 'check_in')
  /** Review writes keep the journal lock, so an Undo queued in any tab syncs first. */
  async reviewWrite<T>(write: () => Promise<T>): Promise<T> {
    try {
      return await this.exclusive(async () => {
        if (this.storageError) throw new Error(this.storageError)
        this.journal = this.readJournal()
        if (this.hasPendingRecording()) {
          try { await this.drain() }
          catch (error) {
            if (this.hasPendingRecording()) throw new Error('Reconnect and finish syncing activity before saving this review.')
            throw error
          } finally { this.publish() }
        }
        return write()
      })
    } finally { if (this.undoRejected) void this.refresh() }
  }
  checkInPreferences = (): CheckInPreferences => this.journal.checkInPreferences ?? { enabled: true, thresholdMinutes: 60 }
  /** Adopt a choice saved by another tab without waiting for the next locked journal read. */
  followCheckInPreferences() {
    const previous = this.checkInPreferences()
    try {
      const raw = this.storage.getItem(storageKey)
      if (!raw) return
      this.journal = { ...this.journal, checkInPreferences: (JSON.parse(raw) as Journal).checkInPreferences }
    } catch { return }
    const next = this.checkInPreferences()
    if (next.enabled === previous.enabled && next.thresholdMinutes === previous.thresholdMinutes) return
    this.state = { ...this.state }
    this.listeners.forEach(listener => listener())
  }
  async setCheckInPreferences(change: Partial<CheckInPreferences>) {
    try {
      await this.exclusive(async () => {
        this.journal = this.readJournal()
        // Merge under the lock so a stale tab keeps the choice it did not change.
        const preferences = { ...this.checkInPreferences(), ...change }
        if (!Number.isInteger(preferences.thresholdMinutes) || preferences.thresholdMinutes < 15 || preferences.thresholdMinutes > 480) throw new Error('Choose 15 to 480 minutes.')
        this.save({ ...this.journal, checkInPreferences: preferences }); this.publish()
      }); return true
    } catch (error) { this.publish(errorMessage(error, 'Could not save settings')); return false }
  }
  async checkIn(event: CheckInEvent): Promise<string | false> {
    let saved: string | false = false
    const observed = this.state.snapshot?.check_in
    try {
      await this.exclusive(async () => {
        if (this.storageError) throw new Error(this.storageError)
        this.journal = this.readJournal()
        const { enabled, thresholdMinutes } = this.checkInPreferences()
        // Another tab can turn check-ins off while a native reading is in progress.
        if (!enabled && ['observe', 'candidate'].includes(event.action)) return
        if (event.action === 'candidate') event = { ...event, enabled, threshold_minutes: thresholdMinutes }
        if (!this.journal.calibration || !observed) throw new Error('Connect to initialize check-ins.')
        const sequence = this.journal.sequence + 1
        const at = Math.max(this.now(), this.journal.lastAction + 1)
        const command: Command = { operation_id: crypto.randomUUID(), device_id: this.journal.device, sequence,
          action_at: new Date(at).toISOString(), calibration: this.journal.calibration, base_cursor: this.journal.snapshot!.cursor,
          target_id: this.state.snapshot?.current?.id ?? null, effective: { mode: 'instant', at: new Date(at).toISOString() }, kind: 'check_in',
          check_in: { generation: observed.generation, rearm: observed.rearm, ...event } }
        this.save({ ...this.journal, sequence, lastAction: at, outbox: [...this.journal.outbox, command] })
        saved = command.operation_id; this.publish(); await this.drain(); this.publish()
      })
    } catch (error) { this.publish(errorMessage(error, 'Could not save check-in')) }
    return saved
  }
  async claimCheckInNotification(candidateOperation: string) {
    const question = this.state.snapshot?.check_in?.question
    if (!question || this.state.offline || this.state.pending || question.candidate_operation_id !== candidateOperation || question.candidate_device !== this.journal.device) return false
    let eligible = false
    await this.exclusive(async () => {
      this.journal = this.readJournal()
      if (this.journal.notificationAttempts?.includes(question.id)) return
      this.save({ ...this.journal, notificationAttempts: [...(this.journal.notificationAttempts ?? []), question.id] })
      eligible = true
    })
    if (!eligible) return false
    const operation = await this.checkIn({ action: 'delivery', question_id: question.id })
    const current = this.state.snapshot?.check_in?.question
    return !this.state.offline && !this.state.pending && current?.id === question.id && current.delivery?.operation_id === operation ? current : false
  }
  async setReportingTimezone(timezone: string) {
    try {
      await this.exclusive(async () => {
        this.journal = this.readJournal()
        const snapshot = await fetchJson<ActivitySnapshot>('/activity/reporting-timezone', { method: 'PUT', body: JSON.stringify({ timezone }) })
        if (this.newer(snapshot)) this.save({ ...this.journal, snapshot })
        this.publish()
      })
      return true
    } catch (error) { this.publish(errorMessage(error, 'Could not save time zone')); return false }
  }
  async command(kind: 'start' | 'switch' | 'stop', taskTypeId?: number, name?: string, retryOnly = false, selection?: ActivitySelection, timing?: { at?: string; targetId: number | null }, onOperation?: (operationId: string) => void, options?: { guard?: ActivityGuard; assistantProposalId?: string }) {
    if (retryOnly) { await this.refresh(); return !this.state.pending && !this.state.error }
    if (kind === 'start') this.startListeners.forEach(listener => listener())
    let saved = false
    const requestedAt = this.now()
    if (kind === 'start' && !selection && taskTypeId == null && !name) {
      const plan = this.currentPlan()
      if (plan) { taskTypeId = plan.task_type_id; name = plan.name ?? undefined; selection = { task_id: plan.task_id, planned_block_id: plan.id, note: plan.note } }
    }
    const observed = { snapshot: this.journal.snapshot, calibration: this.journal.calibration,
      current: this.project()?.current, predecessor: this.journal.outbox.at(-1) }
    try {
      await this.exclusive(async () => {
        if (this.storageError) throw new Error(this.storageError)
        this.journal = this.readJournal()
        if (this.journal.planNow || this.journal.planUndoPending) throw new Error('Reconnect to confirm the plan change before recording another change.')
        if (!this.journal.snapshot?.offline_ready || !this.journal.calibration) throw new Error('Connect once to an updated server to initialize Activity Tracking before recording offline.')
        if (this.journal.outbox.some(command => command.effective.mode === 'server_now')) throw new Error('Reconnect to confirm the previous online change first.')
        const projected = this.project()!
        if (options?.guard && !options.guard(projected)) throw new Error('The reviewed activity or Planned Block changed.')
        if ((kind === 'start') === !!projected.current) throw new Error('Activity changed. Review the current activity.')
        if (kind === 'switch' && !taskTypeId && !name?.trim() && !selection?.task_type_path && !selection?.task_id) throw new Error('Task Type is required')
        const latest = projected.records.reduce((value, row) => Math.max(value, Date.parse(row.end_at ?? row.start_at)), 0)
        const action = Math.max(this.journal.lastAction + 1, latest + 1, requestedAt)
        const at = new Date(action).toISOString()
        // An earlier Start replaces time from that instant onward, exactly as a switch does.
        if (timing && ((timing.targetId ?? null) !== (projected.current?.id ?? null) || (timing.at != null && (!Number.isFinite(Date.parse(timing.at)) || (projected.current ? (kind !== 'switch' || !projected.switch_history_ready) && Date.parse(timing.at) < Date.parse(projected.current.start_at) : !projected.start_history_ready) || Date.parse(timing.at) > requestedAt)))) throw new Error('Choose a valid time no later than now. Review the current activity if it changed.')
        const predecessor = this.journal.outbox.findLast(c => ['start', 'switch', 'stop', 'undo_switch'].includes(c.kind)) ?? (observed.predecessor && ['start', 'switch', 'stop', 'undo_switch'].includes(observed.predecessor.kind) ? observed.predecessor : undefined)
        const command: Command = { operation_id: crypto.randomUUID(), device_id: this.journal.device, sequence: this.journal.sequence + 1,
          action_at: at, calibration: observed.calibration ?? this.journal.calibration, base_cursor: observed.snapshot?.cursor ?? this.journal.snapshot.cursor,
          effective: { mode: 'instant', at: timing?.at ?? at }, target_id: predecessor ? null : observed.current?.id ?? null,
          ...(predecessor ? { predecessor_id: predecessor.operation_id } : {}), kind,
          assistant_proposal_id: options?.assistantProposalId,
          selection_snapshot: true, ...selection,
          ...(taskTypeId == null ? {} : { task_type_id: taskTypeId }), ...(name ? { name } : {}) }
        this.save({ ...this.journal, sequence: command.sequence, lastAction: action, outbox: [...this.journal.outbox, command] })
        this.switchUndo = null
        onOperation?.(command.operation_id)
        if ((kind === 'switch' && projected.switch_history_ready) || (kind === 'start' && timing?.at != null && projected.start_history_ready)) {
          this.offerUndo(this.prepareUndo(projected, command, name || projected.task_types?.find(type => type.id === taskTypeId)?.name || 'activity'))
        }
        saved = true
        this.publish()
      })
    } catch (error) { this.publish(errorMessage(error, 'Could not save activity')); return false }
    if (saved) void this.refresh()
    return saved
  }
  private prepareUndo(before: ActivitySnapshot, command: Command, name: string) {
    const at = command.effective.at!
    const from = command.target_start_at && Date.parse(command.target_start_at) < Date.parse(at) ? command.target_start_at : at
    const end = command.effective.end
    const records = affectedRecords(before, from, end)
    const start = records.reduce((first, row) => Date.parse(row.start_at) < Date.parse(first) ? row.start_at : first, from)
    const restore = { start, end, records, provenance: before.provenance ?? {} }
    return { operationId: command.operation_id, name, at, restore, fingerprint: switchScope(this.project()!, restore) }
  }
  private offerUndo(undo: NonNullable<ActivityRepository['switchUndo']>) {
    this.switchUndo = undo
    this.switchListeners.forEach(listener => listener(undo))
  }
  async quickTrack(message: string) {
    if (!this.state.snapshot) await this.refresh()
    const observed = this.state.snapshot
    const calibration = this.journal.calibration
    if (!observed?.offline_ready || !calibration) throw new Error('Connect to initialize Activity Tracking.')
    const current = observed.current
    const requestId = crypto.randomUUID()
    const submitted = Math.max(Math.floor(this.now()), Math.floor(this.journal.lastAction) + 1)
    const reference = new Date(submitted).toISOString()
    const { stage } = await import('../assistant/localCommands')
    const submission = stage({
      run_id: requestId, message, screen: { page: 'assistant' },
      capabilities: ['account_policy_v1', 'internal_v1', 'tracking_proposal_v2', 'questions_v1'],
      tracking_mode: 'confirm',
    }, true, reference)
    const result = await fetchJson<QuickInterpretation>('/assistant/quick-tracking', { method: 'POST', body: JSON.stringify({
      request_id: requestId, source: 'app', ambient_v1: true, background_v1: true, message, reference_at: reference,
      current: current && { task_type_id: current.task_type_id, name: current.name },
    }) }).catch(error => {
      if (submission?.wait(error)) {
        throw new Error('Saved on this device · Waiting for connection. Open Notifications to edit or cancel.')
      }
      throw error
    })
    submission?.remove()
    if (result.request_id !== requestId) throw new Error('Unexpected tracking response. Try again.')
    if (result.assistant) return 'Use Assistant for this request. No activity was recorded.'
    if (result.action === null) return result.message || 'Describe one activity to track.'
    // A separate browser profile doesn't share this journal. Check for a
    // changed timeline before projecting a live result, even for a no-op.
    // A failed read still permits a durable offline save against the original base.
    if (result.effective_end == null && !this.state.pending) await this.refresh()
    const change = await this.exclusive(async () => {
      if (this.storageError) throw new Error(this.storageError)
      this.journal = this.readJournal()
      const snapshot = this.project()
      if (this.journal.planNow || this.journal.planUndoPending || this.journal.outbox.some(item => item.effective.mode === 'server_now')) throw new Error('Sync pending changes before Quick Tracking.')
      if (!snapshot?.offline_ready || !this.journal.calibration) throw new Error('Connect to initialize Activity Tracking.')
      if (observed.reporting_timezone !== snapshot.reporting_timezone || quickScope(observed, result) !== quickScope(snapshot, result)) {
        this.publish(this.state.error)
        throw new Error('Activity changed. Check Day and try again.')
      }
      // Expiry is checked at delivery. The action and its observed revision
      // belong to submission, even if a refresh recalibrated the clock.
      const now = Math.floor(this.now())
      const kind = quickTrackingKind(result, snapshot, now)
      if (!kind) return null
      const edit = kind === 'edit' ? snapshot.current : null
      // A check-in can advance this installation's sequence while we wait.
      const action = Math.max(submitted, Math.floor(this.journal.lastAction) + 1)
      const saved = Math.max(action, now)
      const live = kind !== 'add' && kind !== 'edit'
      const predecessor = live ? this.journal.outbox.findLast(item => ['start', 'switch', 'stop', 'undo_switch'].includes(item.kind)) : undefined
      const command: Command = {
        operation_id: requestId, quick_tracking_id: requestId, device_id: this.journal.device, sequence: this.journal.sequence + 1,
        calibration, base_cursor: observed.cursor, kind, selection_snapshot: true,
        // Range corrections keep their existing save-time guards. For live
        // actions, distinguish a delayed reply from an earlier offline save.
        action_at: new Date(live ? action : saved).toISOString(),
        quick_journaled_at: live ? new Date(saved).toISOString() : undefined,
        effective: { mode: live ? 'instant' : 'range', at: result.effective_at!, end: result.effective_end ?? undefined },
        task_type_id: result.task_type_id ?? undefined, task_id: result.task_id, name: result.block_name,
        predecessor_id: predecessor?.operation_id, target_id: predecessor || kind === 'add' ? null : snapshot.current?.id ?? null,
        ...(edit && { target_source: snapshot.provenance?.[edit.id] ?? `baseline:${edit.id}`, target_start_at: edit.start_at, note: edit.note, planned_block_id: edit.planned_block_id }),
      }
      this.save({ ...this.journal, sequence: command.sequence, lastAction: saved, outbox: [...this.journal.outbox, command] })
      this.switchUndo = null
      this.publish()
      const selected = snapshot.task_types?.find(type => type.id === result.task_type_id)
      const name = result.block_name || result.task?.title || selected?.name || 'activity'
      const quickType = kind === 'start' || kind === 'switch' ? selected : undefined
      const label = kind === 'stop' ? 'Stopped tracking' : edit ? 'Corrected activity start' : `${kind === 'add' ? 'Recorded' : 'Tracking'} ${name}`
      return { command, undo: this.prepareUndo(snapshot, command, name), quickType,
        label: quickType ? 'Tracking · ' + (quickType.name === 'unspecified' ? 'No Task Type' : quickType.name) : label }
    })
    if (!change) return result.action === 'stop' ? 'Nothing was being tracked at that time.' : 'Already tracking this activity.'
    if (change.command.kind === 'start') this.startListeners.forEach(listener => listener())
    await this.refresh()
    const rejected = this.journal.rejected
    if ((Array.isArray(rejected) ? rejected : [rejected]).some(item => item?.operation_id === requestId)) throw new Error('This change could not sync. Check Day before trying again.')
    if (this.journal.snapshot?.operation_outcomes?.[requestId]?.outcome === 'superseded') throw new Error('Newer activity changed this time. Check Assistant Review.')
    const latest = this.state.snapshot
    settleTypes(change.undo, this.journal.snapshot)
    if (this.journal.sequence === change.command.sequence && latest && switchScope(latest, change.undo.restore) === change.undo.fingerprint) {
      const pending = this.journal.outbox.some(item => item.operation_id === requestId)
      this.offerUndo({ ...change.undo, quickType: pending ? undefined : change.quickType, quickLabel: pending ? `${change.label} · Pending sync` : change.label })
    } else {
      return 'Activity changed after this command. Check Assistant Review before trying again.'
    }
    return null
  }
  private quickTypeSaved(requestId: string, typeId: number) {
    const snapshot = this.journal.snapshot
    return !!snapshot?.current && snapshot.provenance?.[snapshot.current.id] === requestId && snapshot.current.task_type_id === typeId
  }
  private finishQuickType(requestId: string) {
    this.typeAttempt = null
    if (this.switchUndo?.operationId === requestId) this.switchUndo = null
  }
  async changeQuickType(requestId: string, type: TaskType) {
    const earlier = this.typeAttempt?.requestId === requestId ? this.typeAttempt : null
    if (earlier?.unconfirmed) {
      await this.refresh()
      earlier.unconfirmed = !!this.state.error
      if (this.quickTypeSaved(requestId, earlier.typeId) && earlier.typeId === type.id) return this.finishQuickType(requestId)
      if (earlier.unconfirmed && earlier.typeId !== type.id) throw new Error('Reconnect to check the earlier type change first.')
    }
    const offer = this.switchUndo
    if (!offer?.quickType || offer.operationId !== requestId || !this.state.snapshot ||
        this.state.pending || switchScope(this.state.snapshot, offer.restore) !== offer.fingerprint) {
      throw new Error('This recording changed. Check the activity in Day.')
    }
    // A repeated choice reuses its operation. A different one is a new change.
    const attempt = earlier?.typeId === type.id ? earlier
      : { requestId, operationId: crypto.randomUUID(), typeId: type.id, unconfirmed: false }
    this.typeAttempt = attempt
    let result: { record: ActualBlock | null }
    try {
      result = await fetchJson<{ record: ActualBlock | null }>(`/assistant/quick-tracking/${requestId}/type`, {
        method: 'POST', body: JSON.stringify({ operation_id: attempt.operationId, task_type_id: type.id, task_type_name: type.name }),
      })
    } catch (error) {
      const rejected = isWriteRejection(error)
      await this.refresh()
      attempt.unconfirmed = !rejected && !!this.state.error
      if (!rejected && this.quickTypeSaved(requestId, type.id)) return this.finishQuickType(requestId)
      if (attempt.unconfirmed) throw new Error('Could not confirm the type change. Reconnect and choose the same type to check it.')
      throw error
    }
    this.finishQuickType(requestId)
    await this.refresh()
    if (result.record?.task_type_id !== type.id || result.record.end_at !== null) {
      throw new Error('This recording changed. Check the activity in Day.')
    }
  }
  async undoSwitch(operationId: string) {
    if (operationId.startsWith('plan:')) {
      await this.exclusive(async () => {
        this.journal = this.readJournal()
        if (this.offline || this.journal.outbox.length || this.journal.planNow || this.journal.planUndoPending) throw new Error('Connect and sync to undo the plan change.')
        this.save({ ...this.journal, planUndoPending: operationId.slice(5) })
        try { await this.drainPlan(); this.publish() }
        catch (error) { this.publish(errorMessage(error, 'Could not confirm Undo. Reconnect to check its result.')); throw error }
      })
      return
    }
    const attempt = this.typeAttempt
    if (attempt?.requestId === operationId && attempt.unconfirmed) {
      await this.refresh()
      attempt.unconfirmed = !!this.state.error
      if (attempt.unconfirmed) throw new Error('Reconnect to check whether the type change saved, then try Undo again.')
    }
    await this.exclusive(async () => {
      this.journal = this.readJournal()
      const opportunity = this.switchUndo
      if (opportunity) settleTypes(opportunity, this.journal.snapshot)
      const snapshot = this.project()
      if (!opportunity || opportunity.operationId !== operationId || !snapshot || switchScope(snapshot, opportunity.restore) !== opportunity.fingerprint || snapshot.operation_outcomes?.[operationId]?.outcome === 'superseded') throw new ApiHttpError(409, `The affected activity changed. Undo is no longer available.${this.runningActivity()}`)
      const action = Math.max(this.now(), this.journal.lastAction + 1)
      const command: Command = { operation_id: crypto.randomUUID(), device_id: this.journal.device, sequence: this.journal.sequence + 1,
        action_at: new Date(action).toISOString(), calibration: this.journal.calibration!, base_cursor: this.journal.snapshot!.cursor,
        effective: { mode: 'instant', at: new Date(action).toISOString() }, kind: 'undo_switch', target_id: snapshot.current?.id ?? null, undo_operation_id: operationId }
      this.save({ ...this.journal, sequence: command.sequence, lastAction: action, outbox: [...this.journal.outbox, command], undoRestorations: { ...this.journal.undoRestorations, [command.operation_id]: opportunity.restore } })
      this.switchUndo = null
      this.publish()
    })
    this.undoneListeners.forEach(listener => listener(operationId))
    void this.refresh()
  }
  async saveCurrentNote(actual: ActualBlock, note: string | null) {
    await this.exclusive(async () => {
      if (this.storageError) throw new Error(this.storageError)
      this.journal = this.readJournal()
      const { snapshot, calibration, outbox, planNow, planUndoPending } = this.journal
      if (!snapshot?.offline_ready || !calibration || outbox.length || planNow || planUndoPending || actual.id <= 0) {
        throw new Error('Sync this activity before saving notes.')
      }
      if (actual.task_id != null || !isSameRunningActual(snapshot.current, actual)) {
        throw new Error('The Current Activity changed. Reopen its notes to edit.')
      }
      const action = Math.max(this.now(), this.journal.lastAction + 1)
      const command: Command = {
        operation_id: crypto.randomUUID(), device_id: this.journal.device, sequence: this.journal.sequence + 1,
        action_at: new Date(action).toISOString(), calibration, base_cursor: snapshot.cursor,
        kind: 'edit', current_note_only: true, effective: { mode: 'range', at: actual.start_at },
        target_id: actual.id, target_source: snapshot.provenance?.[actual.id] ?? `baseline:${actual.id}`,
        target_start_at: actual.start_at, ...(note == null ? { clear_fields: ['note'] } : { note }),
      }
      this.save({ ...this.journal, sequence: command.sequence, lastAction: action, outbox: [command] })
      try { await this.drain(command.operation_id) }
      finally { this.publish() }
    })
  }

  async correct(kind: 'add' | 'edit' | 'delete', targetId: number | null, patch: ActivityCorrection = {}, options?: CorrectionOptions) {
    try {
      await this.exclusive(async () => {
        this.journal = this.readJournal()
        const snapshot = this.project()
        if (this.storageError) throw new Error(this.storageError)
        if (this.journal.planNow || this.journal.planUndoPending) throw new Error('Reconnect to confirm the plan change before recording another change.')
        if (!snapshot?.offline_ready || !this.journal.calibration) throw new Error('Connect once to initialize Activity Tracking.')
        const target = snapshot.records.find(r => r.id === targetId)
        if (options && !options.guard(snapshot)) throw new Error('The reviewed activity or Planned Block changed.')
        const expected = options?.expectedRecording
        if (expected && !recordingNeedsSave(target, expected, kind === 'delete' ? null : patch)) {
          this.publish()
          return
        }
        const runningEdit = options?.allowRunningEdit && kind === 'edit' && target && !target.end_at
          && snapshot.current?.id === targetId && patch.end_at == null
        if (options?.allowRunningEdit && !runningEdit) throw new Error('The Current Activity changed. Open it again before editing.')
        if (kind !== 'add' && (!target || (!target.end_at && !runningEdit))) throw new Error('Select an ended Actual Block. Use Switch or Stop for the Current Activity.')
        const data = expected ? patch : { ...target, ...patch }
        const start = kind === 'delete' ? target!.start_at : patch.start_at ?? target?.start_at
        const end = kind === 'delete' ? target!.end_at : patch.end_at ?? target?.end_at
        if (!start || (runningEdit ? !(Date.parse(start) <= this.now()) : !end || instant(start) >= instant(end) || Date.parse(end) > this.now())) throw new Error('Choose a positive time range ending no later than now.')
        if (kind !== 'delete') {
          const from = instant(start), until = end ? instant(end) : null
          if (snapshot.records.some(r => r.id !== targetId && (!r.end_at || from < instant(r.end_at))
            && (until === null || instant(r.start_at) < until))) {
            throw new Error('Activity overlaps recorded time. Adjust the other record first.')
          }
        }
        const action = Math.max(this.now(), this.journal.lastAction + 1)
        const localOrigin = this.journal.outbox.find(c => -c.sequence === targetId)
        const priorEdit = this.journal.outbox.findLast(c => c.kind === 'edit' && c.target_id === targetId)
        const command: Command = { operation_id: crypto.randomUUID(), device_id: this.journal.device, sequence: this.journal.sequence + 1,
          action_at: new Date(action).toISOString(), calibration: this.journal.calibration, base_cursor: this.journal.snapshot!.cursor,
          kind, effective: { mode: 'range', at: start, end: end ?? undefined }, target_id: targetId,
          assistant_proposal_id: options?.assistantProposalId,
          expected_recording: expected && target?.end_at ? {
            end_at: target.end_at, updated_at: target.updated_at, reporting_timezone: snapshot.reporting_timezone,
            task_id: target.task_id ?? null, planned_block_id: target.planned_block_id ?? null,
          } : undefined,
          ...(target ? { target_source: priorEdit?.target_source ?? localOrigin?.operation_id ?? snapshot.provenance?.[target.id] ?? `baseline:${target.id}`, target_start_at: target.start_at } : {}),
          task_type_path: data.task_type_path, task_type_id: data.task_type_id, task_id: data.task_id, name: data.name, note: data.note,
          ...(kind === 'add' && patch.planned_block_id != null ? { planned_block_id: patch.planned_block_id } : {}) }
        this.save({ ...this.journal, sequence: command.sequence, lastAction: action, outbox: [...this.journal.outbox, command] })
        options?.onOperation?.(command.operation_id)
        // Keep the editor's draft until an online rejection can be shown
        // beside it. Offline edits still project from the durable outbox.
        if (expected && !this.offline && this.journal.outbox.length === 1) await this.drain(command.operation_id)
        this.publish()
      })
      if (!options?.expectedRecording || this.journal.outbox.length) void this.refresh()
      return true
    } catch (error) { this.publish(errorMessage(error, 'Could not save correction')); return false }
  }
  async countTowardPlan(plan: ActivityPlan, guard?: ActivityGuard, assistantProposalId?: string) {
    try {
      await this.exclusive(async () => {
        this.journal = this.readJournal()
        const snapshot = this.project()
        if (this.storageError) throw new Error(this.storageError)
        if (this.journal.planNow || this.journal.planUndoPending) throw new Error('Reconnect to confirm the plan change before recording another change.')
        if (!snapshot?.offline_ready || !this.journal.calibration) throw new Error('Connect once to initialize Activity Tracking.')
        if (guard && !guard(snapshot)) throw new Error('The reviewed activity or Planned Block changed.')
        const current = snapshot.current
        if (!current || !matchesPlan(current, plan)) throw new Error('Activity changed. Review the current activity.')
        const action = Math.max(this.now(), this.journal.lastAction + 1)
        const localOrigin = this.journal.outbox.find(c => -c.sequence === current.id)
        const priorEdit = this.journal.outbox.findLast(c => c.kind === 'edit' && c.target_id === current.id)
        const command: Command = { operation_id: crypto.randomUUID(), device_id: this.journal.device, sequence: this.journal.sequence + 1,
          action_at: new Date(action).toISOString(), calibration: this.journal.calibration, base_cursor: this.journal.snapshot!.cursor,
          kind: 'edit', effective: { mode: 'range', at: current.start_at }, target_id: current.id,
          assistant_proposal_id: assistantProposalId,
          target_source: priorEdit?.target_source ?? localOrigin?.operation_id ?? snapshot.provenance?.[current.id] ?? `baseline:${current.id}`, target_start_at: current.start_at,
          task_type_id: current.task_type_id, task_id: current.task_id ?? null, name: current.name ?? null, note: current.note ?? null, planned_block_id: plan.id }
        this.save({ ...this.journal, sequence: command.sequence, lastAction: action, outbox: [...this.journal.outbox, command] })
        this.publish()
      })
      void this.refresh()
      return true
    } catch (error) { this.publish(errorMessage(error, 'Could not count this activity toward the plan')); return false }
  }
  currentPlan = () => this.state.snapshot?.plans?.find(p => Date.parse(p.start_at) <= this.now() && this.now() < Date.parse(p.end_at))
  async trackTask(task: { id: number; title: string; task_type_id: number | null; recurrence_kind?: string | null; status: string }) {
    if (task.id < 0 || task.recurrence_kind === 'quota_parent' || task.status === 'completed') return false
    if (!this.state.snapshot) await this.refresh()
    const type = task.task_type_id ?? this.state.snapshot?.task_types?.find(t => t.name === 'unspecified')?.id
    const result = await this.command(this.state.snapshot?.current ? 'switch' : 'start', type, task.title, false, { task_id: task.id })
    if (result) { this.feedback = `Tracking ${task.title}`; this.publish(this.state.error) }
    return result
  }
  adoptPlan = (plan: ActivityPlan, targetId = this.state.snapshot?.current?.id ?? null) => this.command(
    targetId == null ? 'start' : 'switch', plan.task_type_id, plan.name ?? undefined, false,
    { task_id: plan.task_id, planned_block_id: plan.id, note: plan.note }, { targetId },
  )
  retry = () => this.refresh()
}
let shared: ActivityRepository | undefined
export const getActivityRepository = () => shared ??= new ActivityRepository(window.localStorage)
