import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { AssistantPage } from './AssistantPage'
import { fetchJson, fetchVoid } from '../../lib/api/client'
vi.mock('../../components/Layout', () => ({ Layout: ({ children }: { children: React.ReactNode }) => <main>{children}</main> }))
vi.mock('../../lib/api/client', () => ({ fetchJson: vi.fn(), fetchVoid: vi.fn(), protocolHeaders: () => ({}) }))
vi.mock('../activity/activityRepository', () => ({ getActivityRepository: () => ({ refresh: vi.fn() }) }))
const record = { id: 7, name: 'Workout', task_type_id: 2, task_type: { name: 'Gym' }, start_at: '2026-10-23T10:00:37Z', end_at: null }
const row = { id: 1, revision: 'saved-revision', record, receipt: { question: 'Gym now', action: 'start', record }, reviewed: false }
const page = { items: [row], next_before: null, unchecked_count: 1, timezone: 'UTC', task_types: [{ id: 2, name: 'Gym' }] }
beforeEach(() => {
  vi.clearAllMocks()
  vi.unstubAllGlobals()
  sessionStorage.clear()
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
  vi.mocked(fetchJson).mockImplementation(async path => String(path).includes('quick-failures') ? { items: [], next_before: null } : page)
})
it('opens paginated history, restores it after reload, and sends follow-ups to the same conversation', async () => {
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
        review: { proposal_id: 'proposal', status: 'applied', review_targets: [{ before: null, after: { title: 'Saved task' } }] },
        result: { undo_result: null },
      }],
      tracking_proposal: null, tracking_proposal_status: null, tracking_result: null,
    }],
  }
  vi.mocked(fetchJson).mockImplementation(async path => {
    if (path === '/assistant/conversations') return { items: [entry('latest', 'Latest question')], next_before: 'latest' }
    if (path === '/assistant/conversations?before=latest') return { items: [entry('earlier', 'Earlier question')], next_before: null }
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
  expect(screen.getByText('Task changes · Applied')).toBeVisible()
  expect(fetchJson).toHaveBeenCalledWith('/assistant/conversations/earlier/resume', { method: 'POST' })
  first.unmount()

  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  expect(await screen.findByText('Saved answer')).toBeVisible()
  await user.type(screen.getByLabelText('Message Assistant'), 'Follow up')
  await user.click(screen.getByRole('button', { name: 'Send →' }))
  expect(await screen.findByText('Follow-up answer')).toBeVisible()
  expect(fetchVoid).toHaveBeenCalledWith('/assistant/conversations/earlier/runs/earlier-run/ack', { method: 'POST', body: '{}' })
  expect(stream).toHaveBeenCalledTimes(1)
  await user.click(screen.getByRole('button', { name: 'New conversation' }))
  expect(await screen.findByRole('heading', { name: 'What’s on your mind?' })).toBeVisible()
  expect(fetchVoid).toHaveBeenCalledWith('/assistant/conversations/earlier', { method: 'DELETE' })
})
it('sends conversation messages in confirmation mode and explains how to confirm tracking', async () => {
  const user = userEvent.setup()
  vi.mocked(fetchJson).mockResolvedValue({ conversation_id: 'conversation' })
  const request = vi.fn(async (_url: string, options: RequestInit) => {
    const body = JSON.parse(String(options.body))
    expect(body.tracking_mode).toBe('confirm')
    const frames = ['tracking_proposal', 'completed'].map((kind, index) =>
      `event: ${kind}\ndata: ${JSON.stringify({ run_id: body.run_id, sequence: index + 1 })}\n\n`).join('')
    return new Response(frames)
  })
  vi.stubGlobal('fetch', request)
  render(<MemoryRouter><AssistantPage /></MemoryRouter>)
  expect(screen.queryByText(/Track now, review later/)).not.toBeInTheDocument()
  await user.type(screen.getByLabelText('Message Assistant'), 'Gym now')
  await user.click(screen.getByRole('button', { name: 'Send →' }))
  expect(await screen.findByText(/Tracking changes need confirmation/)).toBeInTheDocument()
  expect(request).toHaveBeenCalledTimes(1)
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
  expect(screen.getByText('Check recorded activities and commands that need attention.')).toBeVisible()
  expect(screen.getByRole('checkbox', { name: 'Select Gym now' })).toBeChecked()
  vi.mocked(fetchJson).mockRejectedValueOnce(new Error('An activity changed. Refresh.'))
  await user.click(screen.getByRole('button', { name: 'Mark reviewed (1)' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('An activity changed')
  expect(fetchJson).toHaveBeenLastCalledWith('/assistant/reviews/acknowledge', { method: 'POST', body: JSON.stringify({ items: [{ id: 1, revision: 'saved-revision' }] }) })
  expect(screen.getByRole('checkbox', { name: 'Select Gym now' })).toBeChecked()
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
  const first = vi.mocked(fetchJson).mock.calls.at(-1)!
  expect(JSON.parse(String(first[1]?.body)).start_at).toBe(record.start_at)
  vi.mocked(fetchJson).mockRejectedValueOnce(new Error('Connection lost again'))
  await user.click(screen.getByRole('button', { name: 'Save correction' }))
  await waitFor(() => expect(fetchJson).toHaveBeenLastCalledWith(...first))
})
