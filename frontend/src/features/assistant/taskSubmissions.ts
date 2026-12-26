import { plannerSync } from '../battle-plan/plannerSync'
import { plannerKey, plannerSession } from '../../lib/plannerSession'
import { getActivityRepository } from '../activity/activityRepository'
import { affectsTracking, taskApi, TaskOutcomeUnknown, type TaskOperationResult, type TaskProposal } from './taskProposals'

/** A durable pointer to one confirm or Undo submission. Its identities are saved before any HTTP request (ADR 0019). */
export interface TaskSubmission {
  operationId: string
  proposalId: string
  conversationId: string
  submissionId: string
  kind: 'confirm' | 'undo'
  originalOperationId?: string
  submittedAt: string
  affectsTracking: boolean
  resolved: boolean
  /** Hidden from saved-result lists; the server receipt is untouched. */
  dismissed?: boolean
  result?: TaskOperationResult | null
}

export class TaskProposalRejected extends Error {
  readonly result: TaskOperationResult | null
  constructor(message: string, result: TaskOperationResult | null = null) { super(message); this.result = result }
}

const terminalStatuses = new Set(['cancelled', 'expired', 'stale', 'replaced', 'invalid'])
const storageKey = plannerKey(`timebox.assistant.task-submissions.v1:${import.meta.env.VITE_API_BASE_URL ?? '/api'}`)
const session = plannerSession()
session?.signal.addEventListener('abort', () => {
  try {
    const records: TaskSubmission[] = JSON.parse(localStorage.getItem(storageKey) ?? '[]')
    const pending = records.filter(record => !record.resolved)
    for (const record of pending) delete record.result
    if (pending.length) localStorage.setItem(storageKey, JSON.stringify(pending))
    else localStorage.removeItem(storageKey)
  } catch { localStorage.removeItem(storageKey) }
}, { once: true })
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))

/**
 * Finite foreground work over persisted submission pointers. Pointers are queried, never replayed
 * automatically; Retry reuses the same submission identity and only after the server reports `not_seen`.
 */
export class TaskSubmissionStore {
  private listeners = new Set<() => void>()
  private cache: TaskSubmission[]
  private storage: Storage
  private delays: number[]
  private onReceipt: () => void
  constructor(storage: Storage, options: { delays?: number[]; onReceipt?: () => void } = {}) {
    this.storage = storage
    this.delays = options.delays ?? [0, 1000, 2000]
    this.onReceipt = options.onReceipt ?? (() => {})
    this.cache = this.read()
  }
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener) } }
  records = () => this.cache
  private read(): TaskSubmission[] {
    try { const value = JSON.parse(this.storage.getItem(storageKey) ?? '[]'); return Array.isArray(value) ? value : [] } catch { return [] }
  }
  private write(records: TaskSubmission[]) {
    session?.signal.throwIfAborted()
    try { this.storage.setItem(storageKey, JSON.stringify(records)) } catch { throw new Error('Browser storage failed. Nothing was submitted.') }
    this.cache = records
    this.listeners.forEach(listener => listener())
  }
  /** Must complete before a mutation request is sent. */
  persist(record: TaskSubmission) { this.write([...this.read().filter(r => r.submissionId !== record.submissionId), record]) }
  private save(submissionId: string, patch: Partial<TaskSubmission>) {
    this.write(this.read().map(r => r.submissionId === submissionId ? { ...r, ...patch } : r))
  }
  resolve(submissionId: string, result: TaskOperationResult) { this.save(submissionId, { resolved: true, result }) }
  dismiss(submissionId: string) { this.save(submissionId, { dismissed: true }) }
  latest(operationId: string) { return this.read().filter(r => r.operationId === operationId).at(-1) }

  /** Records a result; returns whether it is a conclusive outcome for the submission. */
  private accept(record: TaskSubmission, result: TaskOperationResult) {
    if (result.operation_id !== record.operationId || result.proposal_id !== record.proposalId) throw new Error('Task result does not match its submission.')
    const terminal = result.receipt != null || ['rolled_back', 'rejected'].includes(result.submission?.state ?? '') ||
      (record.kind === 'confirm' && terminalStatuses.has(result.status))
    if (!terminal) { this.save(record.submissionId, { result }); return false }
    this.resolve(record.submissionId, result)
    if (result.receipt) this.onReceipt()
    if (record.kind === 'undo' && (result.receipt || result.submission?.reason === 'undo_conflict')) {
      // The original receipt stays historical. Show whether its Undo was saved or refused.
      const undo_result = { operation_id: record.operationId, status: result.receipt ? 'applied' as const : 'conflict' as const, receipt: result.receipt }
      for (const original of this.read().filter(r => r.operationId === record.originalOperationId && r.result))
        this.save(original.submissionId, { result: { ...original.result!, undo_result } })
    }
    return true
  }

  /** Establishes unresolved outcomes with bounded status checks. */
  async check(submissionIds?: string[]) {
    let error: unknown = null
    for (const delay of this.delays) {
      const open = this.read().filter(r => !r.resolved && (!submissionIds || submissionIds.includes(r.submissionId)))
      if (!open.length) return
      if (delay) await wait(delay)
      try {
        const results = await taskApi.statuses(open.map(r => ({ operation_id: r.operationId, submission_id: r.submissionId })))
        if (!results) continue
        results.forEach(result => {
          const record = open.find(r => r.operationId === result.operation_id && r.submissionId === result.submission?.submission_id)
          if (record) this.accept(record, result)
        })
        error = null
      } catch (e) { error = e }
    }
    if (error) throw new TaskOutcomeUnknown('Task changes need checking. Connect and choose Check result.')
  }

  private async submit(record: TaskSubmission, send: () => Promise<TaskOperationResult | null>) {
    if (plannerSync) await plannerSync.withDrainedQueue(() => this.persist(record))
    else this.persist(record)
    let result: TaskOperationResult | null = null
    try { result = await send() } catch (e) { if (!(e instanceof TaskOutcomeUnknown)) throw e }
    if (result) this.accept(record, result)
    if (!this.read().find(r => r.submissionId === record.submissionId)?.resolved) {
      try { await this.check([record.submissionId]) } catch { /* The unresolved pointer remains for Check result. */ }
    }
    return this.read().find(r => r.submissionId === record.submissionId)?.result ?? null
  }

  async confirm(proposal: TaskProposal) {
    const previous = this.read().filter(r => r.operationId === proposal.operation_id)
    if (previous.some(r => !r.resolved || r.result?.receipt)) throw new Error('Check the existing Task result before confirming again.')
    const tracking = affectsTracking(proposal)
    if (tracking) {
      // Completion stops linked tracking on the server; queued local activity must land first.
      const activity = getActivityRepository()
      await activity.refresh()
      if (activity.state.pending) throw new Error('Waiting for local activity changes to synchronize. Try again once synced.')
    }
    const reviewed = await taskApi.review(proposal.proposal_id)
    if (reviewed.proposal_id !== proposal.proposal_id || reviewed.conversation_id !== proposal.conversation_id || reviewed.content_hash !== proposal.content_hash)
      throw new Error('The review changed. Review again before confirming.')
    if (reviewed.status !== 'pending' || !reviewed.source_completed_at) {
      const status = (await taskApi.statuses([{ operation_id: proposal.operation_id }]).catch(() => null))?.[0] ?? null
      throw new TaskProposalRejected(`The review is ${reviewed.status}. Refresh and review again.`, status)
    }
    const record: TaskSubmission = { operationId: proposal.operation_id, proposalId: proposal.proposal_id, conversationId: proposal.conversation_id,
      submissionId: crypto.randomUUID(), kind: 'confirm', submittedAt: new Date().toISOString(), affectsTracking: tracking, resolved: false }
    return this.submit(record, () => taskApi.confirm(record.proposalId, record.operationId, record.submissionId))
  }

  /** Explicit retry only, with the SAME submission identity. */
  async retry(submissionId: string) {
    const record = this.read().find(r => r.submissionId === submissionId)
    if (!record || record.resolved) throw new Error('Nothing to retry. Check result.')
    const status = (await taskApi.statuses([{ operation_id: record.operationId, submission_id: record.submissionId }]))?.[0]
    if (!status) throw new TaskOutcomeUnknown('Task changes need checking. Try again shortly.')
    if (this.accept(record, status)) return status
    if (status.submission?.state !== 'not_seen') throw new Error('Check result before retrying.')
    if (record.kind === 'confirm' && (await taskApi.review(record.proposalId)).status !== 'pending') throw new Error('This proposal cannot be retried. Check result.')
    return this.submit(record, () => record.kind === 'undo'
      ? taskApi.undo(record.originalOperationId!, record.operationId, record.submissionId)
      : taskApi.confirm(record.proposalId, record.operationId, record.submissionId))
  }

  /** Apply the entire reversible set using the server-issued Undo operation identity. */
  async undo(operationId: string) {
    const current = (await taskApi.statuses([{ operation_id: operationId }]))?.[0]
    if (!current) throw new TaskOutcomeUnknown('Check the result before Undo.')
    if (current.undo_result?.status !== 'available') throw new Error(current.undo_result?.status === 'applied' ? 'These changes were already undone.' : 'Undo is unavailable because the saved state changed.')
    if (this.read().some(r => r.kind === 'undo' && r.originalOperationId === operationId && !r.resolved)) throw new Error('Check the pending Undo result first.')
    const original = this.latest(operationId)
    const record: TaskSubmission = { operationId: current.undo_result.operation_id, proposalId: current.proposal_id, conversationId: original?.conversationId ?? '',
      submissionId: crypto.randomUUID(), kind: 'undo', originalOperationId: operationId, submittedAt: new Date().toISOString(), affectsTracking: true, resolved: false }
    return this.submit(record, () => taskApi.undo(operationId, record.operationId, record.submissionId))
  }
}

export const createTaskSubmissions = () => new TaskSubmissionStore(window.localStorage, { onReceipt: () => { void getActivityRepository().refresh() } })
