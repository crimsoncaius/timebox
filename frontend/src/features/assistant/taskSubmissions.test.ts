import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ids, taskProposalPayload, taskResult } from './taskFixtures'
import { parseTaskProposal, TaskProposalStore } from './taskProposals'
import { TaskSubmissionStore } from './taskSubmissions'

const activity = vi.hoisted(() => ({ state: { pending: false }, refresh: vi.fn(async () => {}) }))
vi.mock('../activity/activityRepository', () => ({ getActivityRepository: () => activity }))

type Handler = (body: Record<string, unknown>) => Response | Promise<Response>
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
function serve(routes: Record<string, Handler | Handler[]>) {
  const calls: { path: string; body: Record<string, unknown> }[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const path = url.replace(/^.*\/assistant\//, '')
    const body = init.body ? JSON.parse(String(init.body)) : {}
    calls.push({ path, body })
    const route = routes[path]
    const handler = Array.isArray(route) ? route.shift() : route
    if (!handler) throw new Error(`Unexpected ${path}`)
    return handler(body)
  }))
  return calls
}
const pending = () => parseTaskProposal({ ...taskProposalPayload(), status: 'pending', source_completed_at: '2026-10-23T12:00:05Z' })
const review = () => json({ ...pending(), status: 'pending' })

describe('TaskSubmissionStore', () => {
  let storage: Storage
  let store: TaskSubmissionStore
  const onReceipt = vi.fn()
  beforeEach(() => {
    vi.unstubAllGlobals(); vi.clearAllMocks()
    storage = window.localStorage; storage.clear()
    activity.state.pending = false
    store = new TaskSubmissionStore(storage, { delays: [0, 0, 0], onReceipt })
  })

  it('persists the submission identity before confirming and resolves on the receipt', async () => {
    let persistedBeforeHttp = false
    const calls = serve({
      [`task-proposals/${ids.proposal}`]: review,
      [`task-proposals/${ids.proposal}/confirm`]: body => {
        persistedBeforeHttp = store.records().some(r => r.submissionId === body.submission_id && !r.resolved)
        return json({ ...taskResult(), submission: { submission_id: body.submission_id, operation_id: ids.operation, state: 'applied' } })
      },
    })
    const result = await store.confirm(pending())
    expect(persistedBeforeHttp).toBe(true)
    expect(calls.at(-1)!.body).toMatchObject({ revision: 1, operation_id: ids.operation })
    expect(result?.receipt?.outcome).toBe('applied')
    expect(store.latest(ids.operation)).toMatchObject({ resolved: true, kind: 'confirm', affectsTracking: true })
    expect(activity.refresh).toHaveBeenCalled() // complete-now drains local activity first
    expect(onReceipt).toHaveBeenCalled()
    await expect(store.confirm(pending())).rejects.toThrow('Check the existing Task result before confirming again.')
  })

  it('establishes a lost reply by polling status with the same submission', async () => {
    let submission = ''
    const calls = serve({
      [`task-proposals/${ids.proposal}`]: review,
      [`task-proposals/${ids.proposal}/confirm`]: body => { submission = String(body.submission_id); throw new TypeError('network') },
      'task-operations/status': [
        () => json({ status: 'checking', conclusive: false }, 202),
        body => json({ operations: [{ ...taskResult(), submission: { submission_id: (body.operations as { submission_id: string }[])[0].submission_id, operation_id: ids.operation, state: 'applied' } }] }),
      ],
    })
    const result = await store.confirm(pending())
    expect(result?.receipt).not.toBeNull()
    expect(calls.filter(c => c.path === 'task-operations/status').map(c => c.body)).toEqual([
      { operations: [{ operation_id: ids.operation, submission_id: submission }] }, { operations: [{ operation_id: ids.operation, submission_id: submission }] }])
  })

  it('retries only an unseen submission, reusing its identity', async () => {
    const notSeen = (body: Record<string, unknown>) => json({ operations: [{ ...taskResult({ status: 'pending', receipt: null, undo_result: null }),
      submission: { submission_id: (body.operations as { submission_id: string }[])[0].submission_id, operation_id: ids.operation, state: 'not_seen' } }] })
    serve({ [`task-proposals/${ids.proposal}`]: review, [`task-proposals/${ids.proposal}/confirm`]: () => { throw new TypeError('network') }, 'task-operations/status': notSeen })
    expect((await store.confirm(pending()))?.submission?.state).toBe('not_seen')
    const record = store.latest(ids.operation)!
    expect(record.resolved).toBe(false)
    const calls = serve({
      'task-operations/status': notSeen, [`task-proposals/${ids.proposal}`]: review,
      [`task-proposals/${ids.proposal}/confirm`]: body => json({ ...taskResult(), submission: { submission_id: body.submission_id, operation_id: ids.operation, state: 'applied' } }),
    })
    await store.retry(record.submissionId)
    expect(calls.at(-1)!.body.submission_id).toBe(record.submissionId)
    expect(store.latest(ids.operation)!.resolved).toBe(true)
  })

  it('reports a stale review as a conclusive rejected outcome', async () => {
    serve({
      [`task-proposals/${ids.proposal}`]: review,
      [`task-proposals/${ids.proposal}/confirm`]: body => json({ ...taskResult({ status: 'stale', receipt: null, undo_result: null }),
        submission: { submission_id: body.submission_id, operation_id: ids.operation, state: 'rejected', reason: 'stale' } }, 409),
    })
    const result = await store.confirm(pending())
    expect(result).toMatchObject({ status: 'stale', submission: { state: 'rejected' } })
    expect(store.latest(ids.operation)!.resolved).toBe(true)
  })

  it('refuses to submit when the reviewed content changed or the review is no longer pending', async () => {
    serve({ [`task-proposals/${ids.proposal}`]: () => json({ ...pending(), content_hash: 'b'.repeat(64) }) })
    await expect(store.confirm(pending())).rejects.toThrow('The review changed')
    serve({ [`task-proposals/${ids.proposal}`]: () => json({ ...pending(), status: 'expired' }), 'task-operations/status': () => json({ operations: [taskResult({ status: 'expired', receipt: null })] }) })
    await expect(store.confirm(pending())).rejects.toMatchObject({ message: 'The review is expired. Refresh and review again.', result: { status: 'expired' } })
    expect(store.records()).toEqual([])
  })

  it('waits for queued local activity before completing a task that stops tracking', async () => {
    activity.state.pending = true
    await expect(store.confirm(pending())).rejects.toThrow('Waiting for local activity changes')
  })

  it('applies the conflict-checked completion Undo and marks the original receipt undone', async () => {
    storage.setItem(`timebox.assistant.task-submissions.v1:/api`, JSON.stringify([{ operationId: ids.operation, proposalId: ids.proposal, conversationId: ids.conversation,
      submissionId: 'original', kind: 'confirm', submittedAt: '', affectsTracking: true, resolved: true, result: taskResult() }]))
    store = new TaskSubmissionStore(storage, { delays: [0], onReceipt })
    const calls = serve({
      'task-operations/status': () => json({ operations: [taskResult()] }),
      [`task-operations/${ids.operation}/undo`]: body => json({ operation_id: ids.undo, proposal_id: ids.proposal, status: 'applied', status_events: [],
        receipt: { schema_version: 1, operation_id: ids.undo, proposal_id: ids.proposal, original_operation_id: ids.operation, outcome: 'applied', committed_at: '2026-10-23T12:02:00Z', target_id: 9 },
        submission: { submission_id: body.submission_id, operation_id: ids.undo, state: 'applied' } }),
    })
    await store.undo(ids.operation)
    expect(calls.at(-1)!.body).toMatchObject({ undo_operation_id: ids.undo })
    expect(store.records().find(r => r.submissionId === 'original')!.result!.undo_result!.status).toBe('applied')
  })

  it('explains a refused Undo on the original result and releases the submission', async () => {
    storage.setItem(`timebox.assistant.task-submissions.v1:/api`, JSON.stringify([{ operationId: ids.operation, proposalId: ids.proposal, conversationId: ids.conversation,
      submissionId: 'original', kind: 'confirm', submittedAt: '', affectsTracking: true, resolved: true, result: taskResult() }]))
    store = new TaskSubmissionStore(storage, { delays: [0], onReceipt })
    serve({
      'task-operations/status': () => json({ operations: [taskResult()] }),
      [`task-operations/${ids.operation}/undo`]: body => json({ operation_id: ids.undo, proposal_id: ids.proposal, status: 'pending', receipt: null, status_events: [],
        submission: { submission_id: body.submission_id, operation_id: ids.undo, state: 'rejected', reason: 'undo_conflict' } }, 409),
    })
    await store.undo(ids.operation)
    const original = store.records().find(r => r.submissionId === 'original')!
    expect(original.result!.receipt).toEqual(taskResult().receipt)
    expect(original.result!.undo_result).toEqual({ operation_id: ids.undo, status: 'conflict', receipt: null })
    expect(store.records().every(r => r.resolved)).toBe(true)
    expect(onReceipt).not.toHaveBeenCalled()
  })

  it('refuses Undo when the saved state changed', async () => {
    serve({ 'task-operations/status': () => json({ operations: [taskResult({ undo_result: { operation_id: ids.undo, status: 'conflict', receipt: null } })] }) })
    await expect(store.undo(ids.operation)).rejects.toThrow('Undo is unavailable because the saved state changed.')
  })

  it('hides a dismissed saved result without deleting it', async () => {
    serve({ [`task-proposals/${ids.proposal}`]: review, [`task-proposals/${ids.proposal}/confirm`]: body => json({ ...taskResult(), submission: { submission_id: body.submission_id, operation_id: ids.operation, state: 'applied' } }) })
    await store.confirm(pending())
    store.dismiss(store.latest(ids.operation)!.submissionId)
    expect(store.latest(ids.operation)).toMatchObject({ dismissed: true, resolved: true })
  })
})

describe('TaskProposalStore', () => {
  it('activates a draft only after its response completes and replaces older open reviews', () => {
    const store = new TaskProposalStore()
    store.add(taskProposalPayload(), ids.conversation, ids.run)
    expect(store.get(ids.operation)!.status).toBe('draft')
    store.complete(ids.run)
    expect(store.get(ids.operation)).toMatchObject({ status: 'pending', sourceCompleted: true })
    store.refreshed(ids.operation, parseTaskProposal({ ...taskProposalPayload(), proposal_id: ids.refreshed, operation_id: ids.refreshedOp, status: 'pending', source_completed_at: 'x' }))
    expect(store.chain(ids.operation).map(e => e.status)).toEqual(['replaced', 'pending'])
  })
  it('invalidates drafts of failed responses and suspends creation-only reviews before a new message', () => {
    const store = new TaskProposalStore()
    store.add(taskProposalPayload(), ids.conversation, ids.run)
    store.fail(ids.run)
    expect(store.get(ids.operation)!.status).toBe('invalid')
    const creation = { ...taskProposalPayload({ operation_id: ids.refreshedOp, proposal_id: ids.refreshed }),
      operations: [{ op: 'create_task', ref: 'a', title: 'New' }], review_targets: [{ target: { ref: 'a' }, kind: 'ordinary', title: 'New', before: null, after: { title: 'New' }, transitions: [] }] }
    store.add(creation, ids.conversation, ids.run)
    store.complete(ids.run)
    store.beforeSend()
    expect(store.get(ids.refreshedOp)!.status).toBe('suspended')
    expect(() => store.add(taskProposalPayload(), 'another-conversation', ids.run)).toThrow('Invalid proposal identity')
  })
})
