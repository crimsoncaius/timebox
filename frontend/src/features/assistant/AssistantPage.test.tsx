import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { AssistantPage, ChangeHistoryPage } from './AssistantPage'
import { AssistantTranscript } from './AssistantTranscript'
import { ApiHttpError, fetchJson, fetchVoid } from '../../lib/api/client'
import { TaskSubmissionStore } from './taskSubmissions'
import { ids, taskProposalPayload, taskResult } from './taskFixtures'
import type { ChangeHistoryEntry } from './ChangeHistory'
vi.mock('../../components/Layout', () => ({ Layout: ({ children }: { children: React.ReactNode }) => <main>{children}</main> }))
vi.mock('../../lib/api/client', async original => ({ ...await original<object>(), fetchJson: vi.fn(), fetchVoid: vi.fn() }))
const fake = vi.hoisted(() => ({ repo: null as unknown as ReturnType<typeof import('./testFakes').fakeActivityRepository> }))
vi.mock('../activity/activityRepository', () => ({ getActivityRepository: () => fake.repo }))
const record = { id: 7, name: 'Workout', task_type_id: 2, task_type: { name: 'Gym' }, start_at: '2026-10-23T10:00:37Z', end_at: null }
const row = { id: 1, revision: 'saved-revision', record, receipt: { question: 'Gym now', action: 'start', record }, reviewed: false }
const page = { items: [row], next_before: null, unchecked_count: 1, timezone: 'UTC', task_types: [{ id: 2, name: 'Gym' }] }
const emptyPage = { items: [], next_before: null }
const separateReviewFeed = (path: string) => path.includes('quick-failures') || path.startsWith('/change-history')
const emptyConversation = async (_path: string, init?: RequestInit) => ({ attempts: [], id: init?.method === 'POST' ? ids.conversation : null })
const planningReview = (conversation: string, run: string) => ({
  schema_version: 1, proposal_id: ids.proposal, conversation_id: conversation, originating_run_id: run,
  action: 'create_planned_block', title: 'Plan a workout', details: ['Tomorrow, 9:00 to 10:00'], confirm_label: 'Create Planned Block',
  expires_at: '2099-01-01T00:00:00Z',
})
const domainReview = (conversation: string, run: string) => ({
  schema_version: 1, proposal_id: ids.refreshed, conversation_id: conversation, run_id: run, kind: 'time_goal',
  applier: 'server', status: 'pending', title: 'Weekly Gym goal', changes: [{ summary: 'Track two hours per week' }],
  proposed_at: record.start_at, expires_at: '2099-01-01T00:00:00Z',
})
beforeEach(async () => {
  vi.clearAllMocks()
  vi.unstubAllGlobals()
  sessionStorage.clear()
  window.localStorage.clear()
  const { fakeActivityRepository } = await import('./testFakes')
  fake.repo = fakeActivityRepository({ protocol: 'activity-online-v1', cursor: 1, server_at: '2026-10-23T12:00:00Z', reporting_timezone: 'UTC', current: null, records: [],
    offline_ready: true, start_history_ready: true, switch_history_ready: true }, Date.parse('2026-10-23T12:00:00Z'))
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
  vi.mocked(fetchJson).mockImplementation(async path => {
    if (path === '/assistant/current') return { id: null }
    return separateReviewFeed(path) ? emptyPage : page
  })
})

it('prefills date-aware starter prompts without sending a message or creating a conversation', async () => {
  const user = userEvent.setup()
  const snapshot = fake.repo.getSnapshot().snapshot!
  const end = '2026-10-23T10:45:00Z'
  fake.repo.publish({ ...snapshot, records: [{
    ...record, end_at: end, created_at: record.start_at, updated_at: end,
    task_type: { id: record.task_type_id, name: record.task_type.name, created_at: record.start_at, updated_at: end },
    task_id: null, task: null, note: null, planned_block_id: null,
  }] })
  render(<MemoryRouter><AssistantTranscript getScreen={() => ({
    page: 'day', date: '2026-10-23', tasks: [{ id: '1', label: 'Draft release notes' }],
  })} /></MemoryRouter>)
  const ready = await screen.findByRole('button', { name: /Help me plan today from 1 Ready to Plan task/ })
  expect(screen.getByText(/Ask about Fri, Oct 23/)).toBeVisible()
  await user.click(ready)
  const composer = screen.getByRole('textbox', { name: 'Message Assistant' })
  expect(composer).toHaveValue('Help me plan today from 1 Ready to Plan task')
  expect(composer).toHaveFocus()
  await user.click(screen.getByRole('button', { name: /Review 1h 15m of untracked time for today/ }))
  expect(composer).toHaveValue('Review 1h 15m of untracked time for today')
  expect(vi.mocked(fetchJson).mock.calls.map(([path, init]) => [path, init?.method])).toEqual([['/assistant/current', undefined]])
  expect(fetchVoid).not.toHaveBeenCalled()
})
it('opens paginated history and restores the server’s current conversation on a fresh visit', async () => {
  const user = userEvent.setup()
  const entry = (id: string, title: string) => ({
    conversation_id: id, title, preview: title, created_at: record.start_at, updated_at: record.start_at, closed_at: null,
  })
  const saved = {
    ...entry('earlier', 'Earlier question'), attempts: [{
      run_id: 'earlier-run', question: 'Earlier question', answer: 'Saved answer', status: 'completed', acknowledged: false, error: null,
      cards: [{
        schema_version: 1, snapshot_id: 'plan', read_at: record.start_at, reporting_timezone: 'UTC', date: '2026-10-23',
        planned_blocks: [{ name: 'Saved block', task_type: 'Work', start_minute: 600, end_minute: 660 }],
      }],
      task_proposals: [{
        review: taskProposalPayload({ status: 'applied', conversation_id: 'earlier', originating_run_id: 'earlier-run' }),
        result: taskResult({ undo_result: null }),
      }],
      tracking_proposal: null, tracking_proposal_status: null, tracking_result: null,
    }, {
      run_id: 'next-run', question: 'Another question', answer: 'Another saved answer', status: 'completed', acknowledged: false,
      error: null, cards: [], task_proposals: [], tracking_proposal: null, tracking_proposal_status: null, tracking_result: null,
      planning_proposal: { review: planningReview('earlier', 'next-run'), result: { proposal_id: ids.proposal, status: 'applied' } },
    }, {
      run_id: 'goal-run', question: 'Set a goal', answer: '', status: 'completed', acknowledged: true,
      error: null, cards: [], task_proposals: [], tracking_proposal: null, tracking_proposal_status: null, tracking_result: null,
      domain_proposals: [domainReview('earlier', 'goal-run')],
    }],
  }
  let current: string | null = null
  vi.mocked(fetchJson).mockImplementation(async path => {
    if (path === '/assistant/current') return { id: current }
    if (path === '/assistant/conversations?include_ambient=true&archived=false') return { items: [entry('latest', 'Latest question')], next_before: 'latest' }
    if (path === '/assistant/conversations?include_ambient=true&archived=false&before=latest') return { items: [entry('earlier', 'Earlier question')], next_before: null }
    if (path === '/assistant/conversations/earlier/resume' || path === '/assistant/conversations/earlier') return saved
    throw new Error(`Unexpected request: ${path}`)
  })
  const stream = vi.fn(async (url: string, options: RequestInit) => {
    expect(url).toContain('/assistant/conversations/earlier/messages')
    const body = JSON.parse(String(options.body))
    expect(body.message).toBe('Follow up')
    return new Response([
      `event: text_delta\ndata: ${JSON.stringify({ run_id: body.run_id, sequence: 1, text: 'Follow-up answer' })}\n\n`,
      `event: completed\ndata: ${JSON.stringify({ run_id: body.run_id, sequence: 2 })}\n\n`,
    ].join(''))
  })
  vi.stubGlobal('fetch', stream)
  const first = render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Conversation history' }))
  expect(await screen.findByRole('button', { name: 'Latest question' })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Earlier conversations' }))
  await user.click(await screen.findByRole('button', { name: 'Earlier question' }))
  expect(await screen.findByText('Saved answer')).toBeVisible()
  expect(screen.getByText(/Saved block/)).toBeVisible()
  expect(screen.getByText('Task completed')).toBeVisible()
  expect(fetchJson).toHaveBeenCalledWith('/assistant/conversations/earlier/resume', { method: 'POST' })
  first.unmount()

  current = 'earlier'
  sessionStorage.setItem('timebox.assistant.conversation:/api', 'latest')
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  expect(await screen.findByText('Saved answer')).toBeVisible()
  expect(within(screen.getByRole('region', { name: 'Planning proposal' })).getByText('Applied.')).toBeVisible()
  expect(within(screen.getByRole('region', { name: 'Habit, Goal or Setting proposal' })).getByRole('button', { name: 'Confirm' })).toBeEnabled()
  await user.type(screen.getByLabelText('Message Assistant'), 'Follow up')
  await user.click(screen.getByRole('button', { name: 'Send →' }))
  expect(await screen.findByText('Follow-up answer')).toBeVisible()
  expect(fetchVoid).toHaveBeenCalledWith('/assistant/conversations/earlier/runs/earlier-run/ack', { method: 'POST', body: '{}' })
  expect(fetchVoid).toHaveBeenNthCalledWith(2, '/assistant/conversations/earlier/runs/next-run/ack', { method: 'POST', body: '{}' })
  expect(stream).toHaveBeenCalledTimes(1)
  await user.click(screen.getByRole('button', { name: 'New conversation' }))
  expect(await screen.findByRole('heading', { name: 'What’s on your mind?' })).toBeVisible()
  expect(fetchVoid).toHaveBeenCalledWith('/assistant/conversations/earlier', { method: 'DELETE' })
  expect(fetchJson).not.toHaveBeenCalledWith('/assistant/current', expect.objectContaining({ method: 'POST' }))
})

it('loads durable task results on the Assistant page after a reload', async () => {
  new TaskSubmissionStore(window.localStorage).persist({
    operationId: ids.operation, proposalId: ids.proposal, conversationId: ids.conversation,
    submissionId: 'saved-submission', kind: 'confirm', submittedAt: record.start_at, affectsTracking: false, resolved: false,
  })
  const first = render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  expect(screen.getByRole('heading', { name: 'Saved task results' })).toBeVisible()
  first.unmount()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  expect(screen.getByText('Some Task changes still need checking.')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Check result' })).toBeVisible()
})

it('lets the user retry a failed current-conversation lookup', async () => {
  vi.mocked(fetchJson).mockRejectedValueOnce(new Error('Could not load the shared conversation'))
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the shared conversation')
  await user.type(screen.getByLabelText('Message Assistant'), 'What’s next?')
  expect(screen.getByRole('button', { name: 'Send →' })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: 'Refresh conversation' }))
  expect(screen.getByRole('button', { name: 'Send →' })).toBeEnabled()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('allows a queued follow-up while a restored run is active and resumes a closed conversation', async () => {
  const uri = '/assistant/conversations/' + ids.conversation
  const saved = {
    conversation_id: ids.conversation, closed_at: null,
    attempts: [{ run_id: ids.run, question: 'Still thinking', answer: '', status: 'running',
      cards: [], task_proposals: [], tracking_proposal: null, tracking_result: null }],
  }
  vi.mocked(fetchJson).mockResolvedValueOnce({ id: ids.conversation })
    .mockResolvedValueOnce(saved)
    .mockResolvedValueOnce({ ...saved, closed_at: record.start_at, attempts: [{ ...saved.attempts[0], status: 'stopped' }] })
    .mockResolvedValueOnce({ ...saved, attempts: [{ ...saved.attempts[0], status: 'stopped' }] })
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  const refresh = await screen.findByRole('button', { name: 'Refresh conversation' })
  await user.type(screen.getByLabelText('Message Assistant'), 'Follow up')
  expect(screen.getByRole('button', { name: /Send/ })).toBeEnabled()
  await user.click(refresh)
  expect(fetchJson).toHaveBeenCalledWith(uri)
  await user.click(await screen.findByRole('button', { name: 'Resume conversation' }))
  expect(fetchJson).toHaveBeenCalledWith(uri + '/resume', { method: 'POST' })
  await waitFor(() => expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled())
})

const sse = (run: string, events: [string, object][]) => new Response(events.map(([kind, data], index) =>
  `event: ${kind}\ndata: ${JSON.stringify({ ...data, run_id: run, sequence: index + 1 })}\n\n`).join(''))
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
/** Streams one Assistant response, then serves task endpoints from `routes`. */
function serve(events: (run: string) => [string, object][], routes: Record<string, ((body: Record<string, unknown>) => Response)[]> = {}) {
  const calls: { path: string; body: Record<string, unknown> }[] = []
  const request = vi.fn(async (url: string, options: RequestInit) => {
    const body = options.body ? JSON.parse(String(options.body)) : {}
    if (url.endsWith('/messages')) { expect(body.tracking_mode).toBe('account'); return sse(body.run_id, events(body.run_id)) }
    const path = url.replace(/^.*\/assistant\//, '')
    calls.push({ path, body })
    const handler = routes[path]?.shift()
    if (!handler) throw new Error(`Unexpected ${path}`)
    return handler(body)
  })
  vi.stubGlobal('fetch', request)
  return { request, calls }
}
async function ask(text: string) {
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.type(screen.getByLabelText('Message Assistant'), text)
  await user.click(screen.getByRole('button', { name: 'Send →' }))
  return user
}

it('reviews Planning Proposals and checks the same proposal after a lost confirmation', async () => {
  vi.mocked(fetchJson).mockImplementation(emptyConversation)
  const path = 'planning-proposals/' + ids.proposal
  const { calls } = serve(run => [['planning_proposal', planningReview(ids.conversation, run)], ['completed', {}]], {
    [path + '/confirm']: [() => { throw new TypeError('Connection lost') }],
    [path]: [() => json({ schema_version: 1, proposal_id: ids.proposal, status: 'applied', committed_at: record.start_at })],
  })
  const user = await ask('Plan a workout tomorrow')
  const card = await screen.findByRole('region', { name: 'Planning proposal' })
  expect(within(card).getByText('Tomorrow, 9:00 to 10:00')).toBeVisible()
  await user.click(within(card).getByRole('button', { name: 'Create Planned Block' }))
  await user.click(await within(card).findByRole('button', { name: 'Check result' }))
  expect(await within(card).findByText('Applied.')).toBeVisible()
  expect(calls.map(call => call.path)).toEqual([path + '/confirm', path])
})

it('confirms a server-applied domain proposal using its saved identity', async () => {
  vi.mocked(fetchJson).mockImplementation(emptyConversation)
  const path = 'domain-proposals/' + ids.refreshed + '/confirm'
  const { request, calls } = serve(run => [['domain_proposal', domainReview(ids.conversation, run)], ['completed', {}]], {
    [path]: [() => json({ status: 'stale', message: 'The reviewed goal changed.' }, 409)],
  })
  const user = await ask('Set a weekly Gym time goal')
  const card = await screen.findByRole('region', { name: 'Habit, Goal or Setting proposal' })
  expect(within(card).getByText('Track two hours per week')).toBeVisible()
  await user.click(within(card).getByRole('button', { name: 'Confirm' }))
  expect(await within(card).findByText('The reviewed goal changed.')).toBeVisible()
  expect(calls).toEqual([{ path, body: {} }])
  expect(JSON.parse(String(request.mock.calls[0][1].body))).not.toHaveProperty('device_settings')
})

it('shows Android device proposals without confirmation controls', async () => {
  vi.mocked(fetchJson).mockImplementation(emptyConversation)
  const { request } = serve(run => [['domain_proposal', {
    ...domainReview(ids.conversation, run), kind: 'setting', applier: 'device', title: 'Day Review reminder',
    changes: [{ summary: 'Enable the Day Review reminder' }], device_change: { setting: 'day_review_reminder', enabled: true },
  }], ['completed', {}]])
  await ask('Enable my Day Review reminder')
  const card = await screen.findByRole('region', { name: 'Habit, Goal or Setting proposal' })
  expect(within(card).getByText('This change applies on Android devices.')).toBeVisible()
  expect(within(card).queryByRole('button')).toBeNull()
  expect(request).toHaveBeenCalledTimes(1)
})

it('sends conversation messages in confirmation mode and previews the Tracking Proposal for confirmation', async () => {
  vi.mocked(fetchJson).mockImplementation(emptyConversation)
  const proposal = { schema_version: 1, proposal_id: 'p1', action: 'track', task_types: [{ id: 2, path: 'Gym' }], block_name: null, at: null,
    proposed_at: '2026-10-23T11:59:00Z', expires_at: '2026-10-23T12:14:00Z', reporting_timezone: 'UTC' }
  const { request } = serve(() => [['tracking_proposal', proposal], ['completed', {}]])
  const user = await ask('Gym now')
  expect(screen.queryByText(/Track now, review later/)).not.toBeInTheDocument()
  expect(await screen.findByRole('region', { name: 'Tracking proposal' })).toBeInTheDocument()
  expect(screen.queryByText(/Use the Android Assistant/)).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Start' }))
  expect(fake.repo.command).toHaveBeenCalledWith('start', 2, undefined, false, undefined, undefined, expect.any(Function), { assistantProposalId: proposal.proposal_id })
  expect(request).toHaveBeenCalledTimes(1)
  expect(fetchJson).toHaveBeenCalledWith('/assistant/current', { method: 'POST', body: expect.stringContaining('tracking_proposal_v1') })
})

it('confirms a completed Task Proposal, shows the saved receipt and undoes the completion', async () => {
  vi.mocked(fetchJson).mockImplementation(emptyConversation)
  const applied = (submission: unknown, extra = {}) => json({ ...taskResult(extra), submission: { submission_id: submission, operation_id: ids.operation, state: 'applied' } })
  const { calls } = serve(run => [['task_proposal', { ...taskProposalPayload(), originating_run_id: run }], ['completed', {}]], {
    [`task-proposals/${ids.proposal}`]: [() => json({ ...taskProposalPayload(), status: 'pending', source_completed_at: '2026-10-23T12:00:05Z' })],
    [`task-proposals/${ids.proposal}/confirm`]: [body => applied(body.submission_id)],
    'task-operations/status': [() => json({ operations: [taskResult()] })],
    [`task-operations/${ids.operation}/undo`]: [body => json({ operation_id: ids.undo, proposal_id: ids.proposal, status: 'applied', status_events: [],
      receipt: { schema_version: 1, operation_id: ids.undo, proposal_id: ids.proposal, original_operation_id: ids.operation, outcome: 'applied', committed_at: '2026-10-23T12:02:00Z', target_id: 9 },
      submission: { submission_id: body.submission_id, operation_id: ids.undo, state: 'applied' } })],
  })
  // The draft carries its own run id; the store accepts it because the stream's run id matches.
  vi.spyOn(crypto, 'randomUUID').mockReturnValueOnce(ids.run as `${string}-${string}-${string}-${string}-${string}`)
  const user = await ask('I finished my taxes')
  const card = await screen.findByRole('region', { name: 'Task proposal' })
  expect(within(card).getByText('Complete task')).toBeInTheDocument()
  expect(within(card).getByText('Stops the linked running Actual Block.')).toBeInTheDocument()
  await user.click(within(card).getByRole('button', { name: 'Confirm completion' }))
  expect(await screen.findByText('Task completed')).toBeInTheDocument()
  expect(screen.getByText('1 running Actual Blocks stopped.')).toBeInTheDocument()
  expect(calls.find(c => c.path.endsWith('/confirm'))!.body).toMatchObject({ revision: 1, operation_id: ids.operation })
  await user.click(screen.getByRole('button', { name: 'Undo completion' }))
  expect(await screen.findByText(/Completion subsequently undone/)).toBeInTheDocument()
  expect(calls.at(-1)!.body).toMatchObject({ undo_operation_id: ids.undo })
})

it('shows a full proposed description beside a link to the current oversized description', async () => {
  vi.mocked(fetchJson).mockImplementation(emptyConversation)
  const marker = { sha256: 'a'.repeat(64), characters: 7100, bytes: 7100, separate_review: true }
  const base = taskProposalPayload({
    operations: [{ op: 'patch_task', target: { id: 9 }, set: { description: marker } }],
    review_targets: [{ target: { id: 9 }, kind: 'ordinary', title: 'File taxes', before: { description: marker },
      after: { description: marker }, transitions: [] }],
    description_review_available: true, side_effects: {},
  })
  serve(run => [['task_proposal', { ...base, originating_run_id: run }], ['completed', {}]], {
    ['task-proposals/' + ids.proposal]: [() => json({
      ...base, status: 'pending', source_completed_at: record.start_at,
      review_targets: [{ target: { id: 9 }, kind: 'ordinary', title: 'File taxes', before: { description: marker },
        after: { description: 'First line of the replacement.\nSecond line of the replacement.' }, transitions: [] }],
    })],
  })
  const user = await ask('Replace my tax task description')
  const card = await screen.findByRole('region', { name: 'Task proposal' })
  await user.click(within(card).getByRole('button', { name: 'Review description' }))
  expect(await within(card).findByRole('link', { name: 'Open Task Detail' })).toHaveAttribute('href', '/battle-plan?task=9')
  expect(within(card).getByText(/First line of the replacement\. Second line of the replacement\./)).toBeVisible()
  expect(within(card).getByRole('button', { name: 'Confirm changes' })).toBeEnabled()
})

it('shows both a Tracking Proposal and a Task Proposal from the same response', async () => {
  vi.mocked(fetchJson).mockImplementation(emptyConversation)
  serve(run => [['tracking_proposal', {
    schema_version: 1, proposal_id: 'tracking', action: 'track', task_types: [{ id: 2, path: 'Gym' }], block_name: null, at: null,
    proposed_at: '2026-10-23T11:59:00Z', expires_at: '2026-10-23T12:14:00Z', reporting_timezone: 'UTC',
  }], ['task_proposal', { ...taskProposalPayload(), originating_run_id: run }], ['completed', {}]])
  await ask('Track Gym now and complete my tax task')
  expect(within(await screen.findByRole('region', { name: 'Tracking proposal' })).getByRole('button', { name: 'Start' })).toBeEnabled()
  expect(within(screen.getByRole('region', { name: 'Task proposal' })).getByRole('button', { name: 'Confirm completion' })).toBeEnabled()
})

it('shows a stale confirmation as unsaved and offers a refreshed review', async () => {
  vi.mocked(fetchJson).mockImplementation(emptyConversation)
  serve(run => [['task_proposal', { ...taskProposalPayload(), originating_run_id: run }], ['completed', {}]], {
    [`task-proposals/${ids.proposal}`]: [() => json({ ...taskProposalPayload(), status: 'pending', source_completed_at: '2026-10-23T12:00:05Z' })],
    [`task-proposals/${ids.proposal}/confirm`]: [body => json({ ...taskResult({ status: 'stale', receipt: null, undo_result: null }),
      submission: { submission_id: body.submission_id, operation_id: ids.operation, state: 'rejected', reason: 'stale' } }, 409)],
    [`task-proposals/${ids.proposal}/refresh`]: [() => json({ ...taskProposalPayload(), proposal_id: ids.refreshed, operation_id: ids.refreshedOp, status: 'pending', source_completed_at: '2026-10-23T12:03:00Z' })],
  })
  vi.spyOn(crypto, 'randomUUID').mockReturnValueOnce(ids.run as `${string}-${string}-${string}-${string}-${string}`)
  const user = await ask('I finished my taxes')
  await user.click(await screen.findByRole('button', { name: 'Confirm completion' }))
  expect((await screen.findAllByText('Submission rejected. No changes from this submission were saved.')).length).toBeGreaterThan(0)
  await user.click(screen.getByRole('button', { name: 'Refresh review' }))
  expect(await screen.findByText('Pending review. No task changes applied.')).toBeInTheDocument()
  expect(screen.getAllByRole('region', { name: 'Task proposal' })).toHaveLength(2)
  expect(screen.getByRole('button', { name: 'Confirm completion' })).toBeEnabled()
})

it('marks only the inspected revision and exposes a stale batch without losing the selection', async () => {
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  await user.click(await screen.findByRole('checkbox', { name: 'Select Gym now' }))
  expect(screen.queryByText('Correct anything that doesn’t look right.')).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Help: Review activity' }))
  expect(screen.getByText('Correct anything that doesn’t look right.')).toBeVisible()
  fireEvent(screen.getByRole('dialog', { name: 'Review activity' }), new Event('cancel', { cancelable: true }))
  expect(screen.queryByRole('dialog', { name: 'Review activity' })).not.toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: 'Select Gym now' })).toBeChecked()
  vi.mocked(fetchJson).mockRejectedValueOnce(new Error('An activity changed. Refresh.'))
  await user.click(screen.getByRole('button', { name: 'Mark reviewed (1)' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('An activity changed')
  expect(fetchJson).toHaveBeenLastCalledWith('/assistant/reviews/acknowledge', { method: 'POST', body: JSON.stringify({ items: [{ id: 1, revision: 'saved-revision' }] }) })
  expect(screen.getByRole('checkbox', { name: 'Select Gym now' })).toBeChecked()
})
it('appends earlier activity in server order without duplicating rows or dropping selection', async () => {
  const user = userEvent.setup()
  const item = (id: number, question: string) => ({ ...row, id, receipt: { ...row.receipt, question } })
  vi.mocked(fetchJson).mockImplementation(async path => {
    if (separateReviewFeed(path)) return emptyPage
    if (path.includes('&before=2')) return { ...page, items: [item(2, 'Second'), item(1, 'First'), item(1, 'First')] }
    return { ...page, items: [item(3, 'Third'), item(2, 'Second')], next_before: 2 }
  })
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  await user.click(await screen.findByRole('checkbox', { name: 'Select Second' }))
  await user.click(screen.getByRole('button', { name: 'Earlier activity' }))
  await screen.findByRole('checkbox', { name: 'Select First' })
  expect(screen.getAllByRole('checkbox', { name: /^Select (Third|Second|First)$/ }).map(input => input.getAttribute('aria-label')))
    .toEqual(['Select Third', 'Select Second', 'Select First'])
  expect(screen.getByRole('checkbox', { name: 'Select Second' })).toBeChecked()
})
it('retries the exact correction after a lost response and preserves unedited timestamp precision', async () => {
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  await user.click(await screen.findByRole('button', { name: 'Correct' }))
  await user.clear(screen.getByLabelText('Name'))
  await user.type(screen.getByLabelText('Name'), 'Weights')
  vi.mocked(fetchJson).mockRejectedValueOnce(new Error('Connection lost'))
  await user.click(screen.getByRole('button', { name: 'Save correction' }))
  await screen.findByText('Connection lost')
  for (const label of ['Name', 'Start']) expect(screen.getByLabelText(label)).toBeDisabled()
  expect(screen.queryByRole('combobox', { name: 'Task Type' })).toBeNull()
  const first = vi.mocked(fetchJson).mock.calls.at(-1)!
  expect(JSON.parse(String(first[1]?.body)).start_at).toBe(record.start_at)
  vi.mocked(fetchJson).mockRejectedValueOnce(new Error('Connection lost again'))
  await user.click(screen.getByRole('button', { name: 'Retry save' }))
  await waitFor(() => expect(fetchJson).toHaveBeenLastCalledWith(...first))
  vi.mocked(fetchJson).mockRejectedValueOnce(new ApiHttpError(401, 'Sign in again'))
  await user.click(await screen.findByRole('button', { name: 'Retry save' }))
  await screen.findByText('Sign in again')
  expect(screen.getByLabelText('Name')).toBeDisabled()
  vi.mocked(fetchJson).mockRejectedValueOnce(new ApiHttpError(422, 'End must be after start.'))
  await user.click(screen.getByRole('button', { name: 'Retry save' }))
  await screen.findByText('End must be after start.')
  expect(screen.getByLabelText('Name')).toBeEnabled()
  expect(screen.getByLabelText('Name')).toHaveValue('Weights')
  await user.click(screen.getByRole('button', { name: 'Save correction' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  const sent = vi.mocked(fetchJson).mock.calls.filter(([path]) => path.endsWith('/correct')).map(([, init]) => JSON.parse(String(init?.body)))
  expect(sent).toHaveLength(5)
  expect(sent[4].operation_id).not.toBe(sent[0].operation_id)
})

it('asks before closing an edited correction or one with an unknown result', async () => {
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  const open = async () => user.click(await screen.findByRole('button', { name: 'Correct' }))
  const escape = () => fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }))
  await open()
  escape()
  expect(screen.queryByRole('dialog')).toBeNull()
  await open()
  await user.type(screen.getByLabelText('Name'), ' plan')
  escape()
  expect(screen.getByRole('dialog', { name: 'Discard correction?' })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Keep editing' }))
  expect(screen.getByLabelText('Name')).toHaveValue('Workout plan')
  // Browsers can close a dialog on a repeated Escape without a cancelable event.
  const panel = screen.getByRole('dialog', { name: 'Correct activity' })
  panel.removeAttribute('open')
  fireEvent(panel, new Event('close'))
  expect(screen.getByRole('dialog', { name: 'Discard correction?' })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Keep editing' }))
  vi.mocked(fetchJson).mockRejectedValueOnce(new Error('Connection lost'))
  await user.click(screen.getByRole('button', { name: 'Save correction' }))
  await screen.findByText('Connection lost')
  await user.click(screen.getByRole('button', { name: 'Close' }))
  expect(screen.getByRole('dialog', { name: 'Close before checking the save?' })).toBeVisible()
  const reads = vi.mocked(fetchJson).mock.calls.length
  await user.click(screen.getByRole('button', { name: 'Close' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  await waitFor(() => expect(vi.mocked(fetchJson).mock.calls.length).toBeGreaterThan(reads))
  await open()
  await user.type(screen.getByLabelText('Name'), ' plan')
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  await user.click(screen.getByRole('button', { name: 'Discard correction' }))
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('waits for pending activity to sync before correcting or acknowledging a recording', async () => {
  const user = userEvent.setup()
  fake.repo.state = { ...fake.repo.state, pending: true }
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  await user.click(await screen.findByRole('checkbox', { name: 'Select Gym now' }))
  expect(screen.getByRole('button', { name: 'Correct' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Mark reviewed (1)' })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: 'Details' }))
  const details = within(screen.getByRole('dialog'))
  expect(details.getByRole('button', { name: 'Adjust' })).toBeDisabled()
  expect(details.getByRole('button', { name: 'Looks right' })).toBeDisabled()
  await user.click(details.getByRole('button', { name: 'Close' }))
  await user.click(screen.getByRole('button', { name: 'Retry sync' }))
  expect(fake.repo.refresh).toHaveBeenCalled()
  vi.mocked(fetchJson).mockResolvedValueOnce({ ...page, items: [] })
  act(() => { fake.repo.state = { ...fake.repo.state, pending: false }; fake.repo.publish() })
  expect(await screen.findByText('No recorded activities to review')).toBeVisible()
  expect(screen.queryByText(/waiting to sync/)).toBeNull()
})

it.each([true, false])('shows the saved stop time while its record is editable (%s)', async editable => {
  const original = { ...record, end_at: '2026-10-23T21:19:00Z' }
  const stopped = { ...row, correction_available: editable, record: { ...original, end_at: '2026-10-23T21:16:00Z' },
    receipt: { question: 'Stop', action: 'stop', record: original, effective_at: original.end_at } }
  vi.mocked(fetchJson).mockImplementation(async path => separateReviewFeed(path) ? emptyPage : { ...page, items: [stopped] })
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  await user.click(await screen.findByRole('button', { name: 'Details' }))
  const details = within(screen.getByRole('dialog'))
  expect(details.getByText('Stopped at').nextElementSibling).toHaveTextContent(editable ? '9:16' : '9:19')
  await user.click(details.getByRole('button', { name: 'Originally recorded' }))
  expect(details.getByText(/^Stopped at .*9:19/)).toBeVisible()
})

const zoned = { ...page, timezone: 'America/New_York', items: [{ ...row, record: { ...record, start_at: '2026-10-23T14:00:00.123456Z', end_at: '2026-10-23T15:00:00Z' } }] }

it('edits corrections in the Reporting Time Zone rather than the browser zone', async () => {
  vi.mocked(fetchJson).mockImplementation(async (path, init) => separateReviewFeed(path) ? emptyPage : init?.method === 'POST' ? {} : zoned)
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  await user.click(await screen.findByRole('button', { name: 'Correct' }))
  expect(screen.getByText('Times in America/New_York.')).toBeInTheDocument()
  expect(screen.getByLabelText('Start')).toHaveValue('2026-10-23T10:00')
  expect(screen.getByLabelText('End')).toHaveValue('2026-10-23T11:00')
  fireEvent.change(screen.getByLabelText('Start'), { target: { value: '2026-10-23T09:30' } })
  await user.click(screen.getByRole('button', { name: 'Save correction' }))
  const body = JSON.parse(String(vi.mocked(fetchJson).mock.calls.find(c => String(c[0]).endsWith('/correct'))![1]!.body))
  expect(body).toMatchObject({ start_at: '2026-10-23T13:30:00.000Z', end_at: '2026-10-23T15:00:00Z' })
})

it('asks which occurrence a repeated local time means', async () => {
  const fallBack = { ...zoned, items: [{ ...row, record: { ...record, start_at: '2026-11-01T04:00:00Z', end_at: null } }] }
  vi.mocked(fetchJson).mockImplementation(async (path, init) => separateReviewFeed(path) ? emptyPage : init?.method === 'POST' ? {} : fallBack)
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  await user.click(await screen.findByRole('button', { name: 'Correct' }))
  fireEvent.change(screen.getByLabelText('Start'), { target: { value: '2026-11-01T01:30' } })
  await user.selectOptions(screen.getByLabelText('Start occurrence'), 'later')
  await user.click(screen.getByRole('button', { name: 'Save correction' }))
  const body = JSON.parse(String(vi.mocked(fetchJson).mock.calls.find(c => String(c[0]).endsWith('/correct'))![1]!.body))
  expect(body.start_at).toBe('2026-11-01T06:30:00.000Z')
})

it('creates a Task Type inline while correcting', async () => {
  vi.mocked(fetchJson).mockImplementation(async (path, init) => {
    if (separateReviewFeed(path)) return emptyPage
    if (path === '/task-types') return { id: 5, name: 'Gym/Weights', created_at: '', updated_at: '' }
    return init?.method === 'POST' ? {} : page
  })
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  await user.click(await screen.findByRole('button', { name: 'Correct' }))
  await user.click(screen.getByRole('combobox', { name: 'Task Type' }))
  await user.type(screen.getByRole('combobox', { name: 'Task Type' }), 'Gym/Weights')
  await user.click(screen.getByRole('option', { name: 'Create "gym/weights"' }))
  expect(fetchJson).toHaveBeenCalledWith('/task-types', { method: 'POST', body: JSON.stringify({ name: 'gym/weights' }) })
  await user.click(screen.getByRole('button', { name: 'Save correction' }))
  const body = JSON.parse(String(vi.mocked(fetchJson).mock.calls.find(c => String(c[0]).endsWith('/correct'))![1]!.body))
  expect(body.task_type_id).toBe(5)
})

it('shows a Review row in the Day-sheet details view and adjusts from it', async () => {
  vi.mocked(fetchJson).mockImplementation(async path => separateReviewFeed(path) ? emptyPage : zoned)
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Review' }))
  await user.click(await screen.findByRole('button', { name: 'Details' }))
  const sheet = screen.getByRole('dialog', { name: '10:00 – 11:00' })
  expect(within(sheet).getByText('Actual block')).toBeInTheDocument()
  expect(within(sheet).getByText(/Fri, 23 Oct 2026 · America\/New_York · 59 mins/)).toBeInTheDocument()
  expect(within(sheet).getByText('“Gym now”')).toBeInTheDocument()
  expect(within(sheet).getByRole('link', { name: 'Open day →' })).toHaveAttribute('href', '/day/2026-10-23')
  await user.click(within(sheet).getByRole('button', { name: 'Originally recorded' }))
  expect(within(sheet).getByRole('button', { name: 'Hide original recording' })).toBeInTheDocument()
  await user.click(within(sheet).getByRole('button', { name: 'Adjust' }))
  expect(screen.getByRole('heading', { name: 'Correct activity' })).toBeInTheDocument()
})

const change = (id: number, properties: Partial<ChangeHistoryEntry> = {}): ChangeHistoryEntry => ({
  id, occurred_at: '2026-10-23T10:00:00Z', source: 'manual', summary: 'Renamed Morning Plan', details: [], needs_review: false, review_id: null, ...properties,
})

it('opens planner history without depending on Assistant services', async () => {
  const user = userEvent.setup()
  render(<MemoryRouter initialEntries={['/change-history']}><ChangeHistoryPage plannerOnly /></MemoryRouter>)
  expect(await screen.findByText('No changes recorded yet.')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Needs review' }))
  expect(await screen.findByText('No external agent changes to review.')).toBeVisible()
  expect(vi.mocked(fetchJson).mock.calls.map(([path]) => path)).toEqual([
    '/change-history?limit=50', '/change-history?limit=50&needs_review=true',
  ])
})

it('acknowledges external agent changes alongside existing receipts and uncertain commands', async () => {
  const user = userEvent.setup()
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
  const external = change(23, { source: 'mcp', summary: 'Completed Draft agenda', details: ['Removed one planned block'], needs_review: true })
  let acknowledged = false
  vi.mocked(fetchVoid).mockRejectedValueOnce(new Error('Connection lost')).mockImplementation(async () => { acknowledged = true })
  vi.mocked(fetchJson).mockImplementation(async path => {
    if (path === '/change-history?limit=50&needs_review=true') return { ...emptyPage, items: [external] }
    if (path === '/change-history?limit=50') return { ...emptyPage, items: [{ ...external, needs_review: !acknowledged }] }
    if (path.includes('quick-failures')) return { ...emptyPage, items: [{
      id: 'quick-command', command: 'Private spoken command', occurred_at: external.occurred_at, reason: 'Connection lost', status: 'uncertain', history: [],
    }] }
    return page
  })
  render(<MemoryRouter initialEntries={['/assistant?view=review']}><AssistantPage /></MemoryRouter>)

  const externalChanges = screen.getByRole('region', { name: 'External agent changes' })
  expect(await within(externalChanges).findByText('Completed Draft agenda')).toBeVisible()
  expect(within(externalChanges).getByText('Removed one planned block')).toBeVisible()
  expect(await screen.findByRole('checkbox', { name: 'Select Gym now' })).toBeVisible()
  expect(screen.getByText(/Waiting to check recording/)).toBeVisible()
  const acknowledge = within(externalChanges).getByRole('button', { name: 'Mark reviewed' })
  await user.click(acknowledge)
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining('Completed Draft agenda'))
  expect(fetchVoid).not.toHaveBeenCalled()
  await user.click(acknowledge)
  expect(await within(externalChanges).findByRole('alert')).toHaveTextContent('Connection lost')
  expect(acknowledge).toBeVisible()
  await user.click(acknowledge)
  expect(await within(externalChanges).findByText('No external agent changes to review.')).toBeVisible()
  expect(within(externalChanges).getByRole('heading')).toHaveFocus()
  expect(fetchVoid).toHaveBeenLastCalledWith('/change-history/23/acknowledge', { method: 'POST' })
  await user.click(screen.getByRole('button', { name: 'All changes' }))
  expect(await screen.findByText('Completed Draft agenda')).toBeVisible()
  expect(screen.getByText('Reviewed')).toBeVisible()
  expect(screen.queryByText(/Private spoken command/)).toBeNull()
  confirm.mockRestore()
})

it('filters and reorders the ledger from the first page and reviews a grouped change in place', async () => {
  const user = userEvent.setup()
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  const external = change(9, { source: 'mcp', summary: 'Completed Workshop', details: ['Completed the task', 'Stopped tracking'], needs_review: true })
  vi.mocked(fetchJson).mockImplementation(async path => {
    if (path === '/change-history?limit=50') return { items: [change(12)], next_before: 12 }
    if (path === '/change-history?limit=50&source=mcp') return { items: [external], next_before: 9 }
    if (path === '/change-history?limit=50&source=mcp&order=oldest') return { items: [change(2, { source: 'mcp', summary: 'Added Workshop' })], next_before: 2 }
    if (path === '/change-history?limit=50&before=2&source=mcp&order=oldest') return { items: [external], next_before: null }
    throw new Error(`Unexpected request: ${path}`)
  })
  render(<MemoryRouter initialEntries={['/change-history']}><ChangeHistoryPage plannerOnly /></MemoryRouter>)
  expect(await screen.findByText('Renamed Morning Plan')).toBeVisible()
  const source = screen.getByRole('combobox', { name: 'Changed by' })
  await user.click(source)
  await user.click(screen.getByRole('option', { name: 'External agent' }))
  expect(source).toHaveFocus()
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  expect(await screen.findByText(external.summary)).toBeVisible()
  expect(screen.queryByText('Renamed Morning Plan')).toBeNull()
  const sort = screen.getByRole('combobox', { name: 'Sort changes' })
  await user.click(sort)
  await user.keyboard('{ArrowDown}{Escape}')
  expect(sort).toHaveTextContent('Newest first')
  expect(sort).toHaveAttribute('aria-expanded', 'false')
  await user.keyboard('{Enter}{ArrowDown}{Enter}')
  expect(sort).toHaveTextContent('Oldest first')
  expect(await screen.findByText('Added Workshop')).toBeVisible()
  expect(screen.queryByText(external.summary)).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Later changes' }))
  expect(await screen.findByText('2 entries')).toBeVisible()
  expect(screen.getByText('Stopped tracking')).not.toBeVisible()
  await user.click(screen.getByText(external.summary))
  expect(screen.getByText('Stopped tracking')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Mark reviewed' }))
  expect(await screen.findAllByText('Reviewed')).toHaveLength(2)
  expect(screen.getByRole('button', { name: /Completed Workshop/ })).toHaveFocus()
  confirm.mockRestore()
})

it('groups entries by reporting date and folds consecutive additions across pages', async () => {
  const user = userEvent.setup()
  fake.repo.publish({ ...fake.repo.getSnapshot().snapshot!, reporting_timezone: 'Asia/Singapore' })
  const goal = (id: number, occurred_at: string, name: string) => change(id, {
    occurred_at, summary: `Added Time Goal for “${name}”`, details: ['Period every week'],
  })
  vi.mocked(fetchJson).mockImplementation(async path => {
    if (path === '/change-history?limit=50') return { items: [goal(13, '2026-10-23T16:01:00Z', 'Focus')], next_before: 13 }
    if (path === '/change-history?limit=50&before=13') return { items: [
      goal(12, '2026-10-23T16:00:10Z', 'Learning'),
      goal(11, '2026-10-23T15:59:59Z', 'Writing'),
    ], next_before: null }
    throw new Error(`Unexpected request: ${path}`)
  })
  render(<MemoryRouter initialEntries={['/change-history']}><ChangeHistoryPage plannerOnly /></MemoryRouter>)
  expect(await screen.findByText('Added Time Goal for “Focus”')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Earlier changes' }))
  const burst = await screen.findByRole('button', { name: /Added 2 Time Goals/ })
  expect(burst).toHaveAttribute('aria-expanded', 'false')
  expect(screen.getByText('Added Time Goal for “Writing”')).toBeVisible()
  expect(screen.getByText('Added Time Goal for “Focus”')).not.toBeVisible()
  expect(screen.getByRole('heading', { name: /Sat, Oct 24/ })).toBeVisible()
  expect(screen.getByRole('heading', { name: /Fri, Oct 23/ })).toBeVisible()
  await user.click(burst)
  expect(screen.getByText('Added Time Goal for “Focus”')).toBeVisible()
  expect(screen.getByText('Added Time Goal for “Learning”')).toBeVisible()
})

it('acknowledges only the receipt revision inspected from the ledger and refreshes its status', async () => {
  const user = userEvent.setup()
  let reviewed = false
  vi.mocked(fetchJson).mockImplementation(async (path, init) => {
    if (path === '/change-history?limit=50') return { ...emptyPage, items: [change(10, { source: 'quick_tracking', review_id: row.id, needs_review: !reviewed })] }
    if (path === '/assistant/reviews?reviewed=false&before=2') return page
    if (path === '/assistant/reviews/acknowledge' && init?.method === 'POST') {
      reviewed = true
      return { reviewed: 1 }
    }
    throw new Error(`Unexpected request: ${path}`)
  })
  render(<MemoryRouter initialEntries={['/change-history']}><ChangeHistoryPage plannerOnly={false} /></MemoryRouter>)
  await user.click(await screen.findByRole('button', { name: 'View receipt' }))
  await user.click(await screen.findByRole('button', { name: 'Looks right' }))
  expect(fetchJson).toHaveBeenCalledWith('/assistant/reviews/acknowledge', {
    method: 'POST', body: JSON.stringify({ items: [{ id: row.id, revision: row.revision }] }),
  })
  expect(await screen.findByText('Reviewed')).toBeVisible()
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('pages the privacy-safe feed in order and opens the exact receipt in its existing correction flow', async () => {
  const user = userEvent.setup()
  const failure = change(26, { source: 'quick_tracking', summary: 'Quick Tracking result uncertain', needs_review: true })
  const receipt = change(25, { source: 'assistant', summary: 'Started tracking Workout', needs_review: true, review_id: 41 })
  vi.mocked(fetchJson).mockImplementation(async (path, init) => {
    if (path === '/change-history?limit=50') return { items: [failure, receipt], next_before: 25 }
    if (path === '/change-history?limit=50&before=25') return { ...emptyPage, items: [receipt, change(24)] }
    if (path === '/assistant/reviews?reviewed=false&before=42') return { ...page, items: [{ ...row, id: 40, receipt: { ...row.receipt, question: 'Wrong command' } }] }
    if (path === '/assistant/reviews?reviewed=true&before=42' || path === '/assistant/reviews?reviewed=true') return { ...page, items: [{ ...row, id: 41, reviewed: true }] }
    if (path.includes('quick-failures')) return emptyPage
    if (path.endsWith('/correct') && init?.method === 'POST') return {}
    throw new Error(`Unexpected request: ${path}`)
  })
  render(<MemoryRouter initialEntries={['/assistant?view=review&review_tab=all-changes']}><AssistantPage /></MemoryRouter>)

  expect(await screen.findByText(failure.summary)).toBeVisible()
  expect(screen.queryByText(/Gym now/)).toBeNull()
  expect(screen.queryByRole('button', { name: 'Mark reviewed' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Earlier changes' }))
  expect(await screen.findByText('Renamed Morning Plan')).toBeVisible()
  expect(screen.getAllByText(receipt.summary)).toHaveLength(1)
  expect(screen.getAllByRole('listitem')).toHaveLength(3)
  await user.click(screen.getByRole('button', { name: 'View receipt' }))
  const details = await screen.findByRole('dialog', { name: /10:00/ })
  expect(within(details).getByText('“Gym now”')).toBeVisible()
  await user.click(within(details).getByRole('button', { name: 'Adjust' }))
  expect(screen.getByRole('dialog', { name: 'Correct activity' })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Save correction' }))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Correct activity' })).toBeNull())
  expect(fetchJson).toHaveBeenCalledWith('/assistant/reviews/41/correct', expect.objectContaining({ method: 'POST' }))
  await user.click(screen.getByRole('button', { name: 'Reviewed receipts' }))
  expect(await screen.findByText('“Gym now”')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Correct' })).toBeEnabled()
  expect(screen.queryByText(receipt.summary)).toBeNull()
})
