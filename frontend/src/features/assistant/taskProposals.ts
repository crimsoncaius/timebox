import type { TaskSubmissionStore } from './taskSubmissions'
import { ApiHttpError, protocolHeaders } from '../../lib/api/client'

/** One reviewed Task, Subtask or Recurring Task Series in an immutable Task Proposal (ADR 0019). */
export type TaskTargetKind = 'ordinary' | 'subtask' | 'occurrence' | 'session' | 'series'

export interface TaskReviewTarget {
  target: { id?: number; ref?: string; series_id?: number }
  kind: TaskTargetKind
  title: string
  parent?: unknown
  before: Record<string, unknown> | null
  after: Record<string, unknown>
  transitions: string[]
}
export interface TaskProposal {
  proposal_id: string
  operation_id: string
  conversation_id: string
  originating_run_id: string
  content_hash: string
  expires_at: string
  request_anchor: { received_at: string; reporting_timezone: string }
  operations: { op: string; [key: string]: unknown }[]
  review_targets: TaskReviewTarget[]
  side_effects: Record<string, Record<string, unknown>>
  references: Record<string, { id: number; name?: string; path?: string }>
  description_review_available: boolean
  parent_ids?: number[]
  creation_fields?: Record<string, string[]>
  status: string
  source_completed_at?: string | null
  supersedes_proposal_id?: string | null
}
export interface TaskReceipt {
  operation_id: string; proposal_id: string; committed_at: string; outcome: string
  created?: Record<string, number>
  changes?: { target_id: number; kind: TaskTargetKind; changed_fields: string[]; approved_after_values: Record<string, unknown> }[]
  effects?: { stopped_actual_ids?: number[]; removed_plan_ids?: number[]; cleared_fields?: unknown[]; [key: string]: unknown }
  undo?: { undo_operation_id: string; eligible: boolean; limitations?: string }
  original_operation_id?: string
  target_id?: number
  target_ids?: number[]
}
export interface TaskOperationResult {
  operation_id: string
  proposal_id: string
  status: string
  receipt: TaskReceipt | null
  submission: { submission_id: string; operation_id: string; state: 'not_seen' | 'executing' | 'rolled_back' | 'rejected' | 'applied'; reason?: string | null } | null
  status_events?: unknown[]
  undo_result?: { operation_id: string; status: 'available' | 'applied' | 'conflict'; receipt: TaskReceipt | null } | null
}

const lifecycles = new Set(['draft', 'pending', 'applied', 'stale', 'cancelled', 'replaced', 'expired', 'invalid', 'suspended'])
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/

/** A bounded structural check; malformed payloads interrupt the response rather than render. */
export function parseTaskProposal(data: Record<string, unknown>): TaskProposal {
  if (data.schema_version !== 1 || data.revision !== 1) throw new Error('Unsupported task proposal')
  for (const key of ['proposal_id', 'operation_id', 'conversation_id', 'originating_run_id'])
    if (typeof data[key] !== 'string' || !uuid.test(data[key] as string)) throw new Error('Invalid task proposal identity')
  if (typeof data.status !== 'string' || !lifecycles.has(data.status)) throw new Error('Invalid task proposal status')
  if (typeof data.content_hash !== 'string' || !/^[0-9a-f]{64}$/.test(data.content_hash)) throw new Error('Invalid task proposal')
  if (!Array.isArray(data.operations) || data.operations.length < 1 || data.operations.length > 20) throw new Error('Invalid task proposal')
  if (!Array.isArray(data.review_targets) || data.review_targets.length < 1 || data.review_targets.length > 25) throw new Error('Invalid task proposal')
  if (!Number.isFinite(Date.parse(String(data.expires_at)))) throw new Error('Invalid task proposal')
  const proposal = { ...data }
  delete proposal.run_id
  delete proposal.sequence
  return proposal as unknown as TaskProposal
}

export const creationOnly = (p: TaskProposal) =>
  p.review_targets.every(t => t.before == null) && p.review_targets.some(t => t.kind === 'ordinary') && p.review_targets.every(t => !t.transitions.length)
export const affectsTracking = (p: TaskProposal) => p.operations.some(op => op.op === 'complete_now')

/** The request reached no conclusive answer: the outcome must be established by a status check. */
export class TaskOutcomeUnknown extends Error {}

/**
 * Task endpoints answer conflicts with a result payload rather than a bare error, and answer
 * an uncertain database with 202 `checking`. Both must stay distinguishable from rejection.
 */
async function taskRequest<T>(path: string, init: RequestInit = {}): Promise<T | null> {
  let response: Response
  try {
    response = await fetch(`${import.meta.env.VITE_API_BASE_URL || '/api'}/assistant/${path}`, {
      ...init, signal: AbortSignal.timeout(30000), headers: { 'Content-Type': 'application/json', ...protocolHeaders() },
    })
  } catch (error) { throw new TaskOutcomeUnknown('Cannot reach Timebox. Check your connection, then check the result.', { cause: error }) }
  let data: Record<string, unknown> = {}
  try { data = await response.json() } catch { /* An empty or non-JSON body is handled below. */ }
  if (data.status === 'checking') return null
  if (response.ok || 'operation_id' in data) return data as T
  if (response.status >= 500) throw new TaskOutcomeUnknown('Could not establish the Task result. Check result.')
  const detail = data.detail
  throw new ApiHttpError(response.status, typeof detail === 'string' ? detail : detail && typeof detail === 'object' && 'reason' in detail ? `Task change ${String((detail as { reason: unknown }).reason)}.` : 'Task request was rejected.')
}
const post = (body: unknown = {}): RequestInit => ({ method: 'POST', body: JSON.stringify(body) })

export const taskApi = {
  review: async (id: string) => {
    const data = await taskRequest<Record<string, unknown>>(`task-proposals/${id}`)
    if (!data) throw new TaskOutcomeUnknown('Could not load the review. Try again.')
    return data as unknown as TaskProposal
  },
  confirm: (proposalId: string, operationId: string, submissionId: string) =>
    taskRequest<TaskOperationResult>(`task-proposals/${proposalId}/confirm`, post({ revision: 1, operation_id: operationId, submission_id: submissionId })),
  undo: (originalOperationId: string, undoOperationId: string, submissionId: string) =>
    taskRequest<TaskOperationResult>(`task-operations/${originalOperationId}/undo`, post({ undo_operation_id: undoOperationId, submission_id: submissionId })),
  statuses: async (operations: { operation_id: string; submission_id?: string }[]) =>
    (await taskRequest<{ operations: TaskOperationResult[] }>('task-operations/status', post({ operations })))?.operations ?? null,
  dismiss: (id: string) => taskRequest<TaskOperationResult>(`task-proposals/${id}/dismiss`, post()),
  keep: (id: string) => taskRequest<TaskOperationResult>(`task-proposals/${id}/keep`, post()),
  refresh: async (id: string) => {
    const data = await taskRequest<Record<string, unknown>>(`task-proposals/${id}/refresh`, post())
    if (!data) throw new TaskOutcomeUnknown('Could not refresh the review. Try again.')
    if ('reason' in data || !('proposal_id' in data)) throw new ApiHttpError(409, 'This review cannot be refreshed. Make a new request.')
    return data as unknown as TaskProposal
  },
}

export interface TaskProposalEntry {
  proposal: TaskProposal
  /** Local lifecycle: draft until its response completes, then pending; HTTP owns later state. */
  status: string
  sourceCompleted: boolean
  result?: TaskOperationResult | null
  replacedBy?: string
  busy?: boolean
  error?: string | null
}

/**
 * The Task Proposals of one conversation, keyed by operation. The transcript reports stream
 * events; cards read and update entries. A refreshed review chains from the one it replaces.
 */
export class TaskProposalStore {
  private entries = new Map<string, TaskProposalEntry>()
  private listeners = new Set<() => void>()
  private version = 0
  readonly submissions?: TaskSubmissionStore
  constructor(submissions?: TaskSubmissionStore) { this.submissions = submissions }
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener) } }
  getVersion = () => this.version
  get = (operationId: string) => this.entries.get(operationId)
  restore(saved: { review: TaskProposal; result: TaskOperationResult }[]) {
    this.entries.clear()
    const operations = new Map(saved.map(({ review }) => [review.proposal_id, review.operation_id]))
    for (const { review, result } of saved) {
      this.entries.set(review.operation_id, { proposal: review, status: result.status, sourceCompleted: !!review.source_completed_at, result })
      const prior = operations.get(review.supersedes_proposal_id ?? '')
      const entry = prior && this.entries.get(prior)
      if (entry) entry.replacedBy = review.operation_id
    }
    this.emit()
  }
  private emit() { this.version++; this.listeners.forEach(l => l()) }
  private set(operationId: string, entry: TaskProposalEntry) { this.entries.set(operationId, entry); this.emit() }
  update(operationId: string, patch: Partial<TaskProposalEntry>) {
    const entry = this.entries.get(operationId)
    if (entry) this.set(operationId, { ...entry, ...patch })
  }
  /** A `task_proposal` stream event. */
  add(data: Record<string, unknown>, conversationId?: string, runId?: string) {
    const proposal = parseTaskProposal(data)
    if ((conversationId && proposal.conversation_id !== conversationId) || (runId && proposal.originating_run_id !== runId) || proposal.status !== 'draft')
      throw new Error('Invalid proposal identity')
    this.set(proposal.operation_id, { proposal, status: 'draft', sourceCompleted: false })
    return proposal
  }
  private replaceOpen() {
    for (const [id, entry] of this.entries) if (['pending', 'suspended'].includes(entry.status)) this.entries.set(id, { ...entry, status: 'replaced' })
  }
  /** Only a saved terminal response activates its draft, replacing earlier open reviews. */
  complete(runId: string) {
    const drafts = [...this.entries.values()].filter(e => e.proposal.originating_run_id === runId && e.status === 'draft')
    if (!drafts.length) return
    this.replaceOpen()
    for (const entry of drafts) this.entries.set(entry.proposal.operation_id, { ...entry, status: 'pending', sourceCompleted: true })
    this.emit()
  }
  /** Stopped, failed or interrupted responses cannot authorize confirmation. */
  fail(runId: string) {
    for (const entry of this.entries.values()) if (entry.proposal.originating_run_id === runId && entry.status === 'draft')
      this.entries.set(entry.proposal.operation_id, { ...entry, status: 'invalid' })
    this.emit()
  }
  /** The server suspends creation-only reviews while the user revises; mirror it before sending. */
  beforeSend() {
    for (const entry of this.entries.values()) if (entry.status === 'pending' && creationOnly(entry.proposal))
      this.entries.set(entry.proposal.operation_id, { ...entry, status: 'suspended' })
    this.emit()
  }
  refreshed(previous: string, next: TaskProposal) {
    this.replaceOpen()
    const old = this.entries.get(previous)
    if (old) this.entries.set(previous, { ...old, status: 'replaced', busy: false, replacedBy: next.operation_id })
    this.entries.set(next.operation_id, { proposal: next, status: next.status, sourceCompleted: !!next.source_completed_at })
    this.emit()
  }
  /** The review shown in one transcript slot: the original, followed by each refresh that replaced it. */
  chain(operationId: string) {
    const out: TaskProposalEntry[] = []
    let id: string | undefined = operationId
    while (id && out.length < 20) { const entry = this.entries.get(id); if (!entry) break; out.push(entry); id = entry.replacedBy }
    return out
  }
}
