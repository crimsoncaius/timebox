import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { fetchJson, fetchVoid } from '../../lib/api/client'
import { AssistantTranscript } from './AssistantTranscript'
import { ids, taskProposalPayload } from './taskFixtures'
import { MarkdownAnswer } from './MarkdownAnswer'

vi.mock('../../lib/api/client', async original => ({ ...await original<object>(), fetchJson: vi.fn(), fetchVoid: vi.fn() }))

type Frame = [kind: string, data?: Record<string, unknown>]
const frame = (runId: string, sequence: number, [kind, data]: Frame, line = '\n') =>
  `event: ${kind}${line}data: ${JSON.stringify({ run_id: runId, sequence, ...data })}${line}${line}`
const snapshot = { read_at: '2026-10-23T10:00:00Z', reporting_timezone: 'UTC' }
const taskCard = { ...snapshot, snapshot_id: 'task-snapshot', schema_version: 4, kind: 'tasks', count_relation: 'exact', matching_count: 1,
  completeness: 'complete', limitations: [], rows: [{ id: 7, title: 'Prepare slides', kind: 'ordinary', availability: 'available', ready_to_plan: true }] }

function reply(...frames: Frame[]) {
  return async (_url: string, init: RequestInit) => {
    const { run_id } = JSON.parse(String(init.body))
    return new Response(frames.map((entry, i) => frame(run_id, i + 1, entry)).join(''))
  }
}

function openStream() {
  let controller: ReadableStreamDefaultController<Uint8Array>
  let runId: string
  let sequence = 0
  const encoder = new TextEncoder()
  return {
    request: async (_url: string, init: RequestInit) => {
      runId = JSON.parse(String(init.body)).run_id
      return new Response(new ReadableStream<Uint8Array>({ start(value) { controller = value } }))
    },
    emit(...entries: Frame[]) {
      for (const entry of entries) {
        const data = frame(runId, ++sequence, entry, '\r\n')
        controller.enqueue(encoder.encode(data.slice(0, -3)))
        controller.enqueue(encoder.encode(data.slice(-3)))
      }
    },
  }
}

function view() {
  const user = userEvent.setup()
  render(<MemoryRouter><AssistantTranscript /></MemoryRouter>)
  return { user, send: async (message: string) => {
    await user.type(screen.getByRole('textbox', { name: 'Message Assistant' }), message)
    await user.click(screen.getByRole('button', { name: 'Send →' }))
  } }
}

beforeEach(() => {
  sessionStorage.clear()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
  vi.mocked(fetchJson).mockImplementation(async (_path, init) => ({ attempts: [], id: init?.method === 'POST' ? 'conversation' : null }))
  vi.mocked(fetchVoid).mockResolvedValue(undefined)
})

it('negotiates version 2 tracking and renders a card-only Task answer', async () => {
  const capabilities = ['account_policy_v1', 'questions_v1', 'tracking_proposal_v1', 'tracking_proposal_v2', 'activity_cards_v1', 'plan_card_v1', 'answer_reset_v1', 'planning_proposal_v1', 'domain_proposals_v1']
  const request = vi.fn(reply(['started'], ['task_card', taskCard], ['future_event', { note: 'extra' }], ['completed']))
  vi.stubGlobal('fetch', request)
  await view().send('What tasks can I plan?')
  expect(await screen.findByRole('heading', { name: 'Saved Tasks' })).toBeVisible()
  expect(screen.getByText('Ready to Plan')).toBeVisible()
  expect(screen.getByRole('link', { name: 'Open current Task Prepare slides' })).toHaveAttribute('href', '/battle-plan?task=7')
  expect(fetchJson).toHaveBeenCalledWith('/assistant/current', { method: 'POST', body: JSON.stringify({ capabilities }) })
  expect(request.mock.calls[0][0]).toMatch(/\/assistant\/conversations\/conversation\/messages$/)
  expect(JSON.parse(String(request.mock.calls[0][1].body)).capabilities).toEqual(capabilities)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('keeps mixed cards in wire order, expands Task Types, and groups period totals once', async () => {
  const blocks = { ...snapshot, schema_version: 2, snapshot_id: 'blocks', date: '2026-10-23', lane: 'both', blocks: [
    { id: 35, name: 'Writing session', task_type: 'Work/Writing', lane: 'actual', start_at: '2026-10-22T23:30:00Z', end_at: '2026-10-23T01:00:00Z',
      running: true, duration_minutes: 90, minutes_in_date: 60, supporting_note: 'PRIVATE NOTE' },
  ] }
  const type = (task_type: string, planned_seconds: number, actual_seconds: number) => ({ task_type, planned_seconds, actual_seconds })
  const types = { ...snapshot, schema_version: 3, snapshot_id: 'types', start: '2026-10-21', end: '2026-10-23', lane: 'both',
    types: [type('Work', 1800, 3600), type('Work', 1800, 3600), type('Work/Writing', 1800, 0)] }
  const plan = { ...snapshot, schema_version: 1, snapshot_id: 'plan', date: '2026-10-22', planned_blocks: [
    { start_minute: 480, end_minute: 525, task_type: 'Gym' },
  ] }
  vi.stubGlobal('fetch', vi.fn(reply(['plan_card', blocks], ['plan_card', types], ['plan_card', plan], ['text_delta', { text: '**Summary**' }], ['completed'])))
  const { user, send } = view()
  await send('Show the plan and actual time.')
  expect(await screen.findByRole('heading', { name: 'Planned and Actual Blocks' })).toBeVisible()
  expect(screen.getByText(/1h 30m total · 1h this day · Running at read time/)).toBeVisible()
  expect(screen.queryByText('PRIVATE NOTE')).not.toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Open Day' })).toHaveAttribute('href', '/day/2026-10-23')
  await user.click(screen.getByRole('button', { name: /card 2 of 3/ }))
  expect(screen.getByText('· 2h actual / 1h planned · +1h')).toBeVisible()
  await user.click(screen.getByText('Work', { exact: true }))
  expect(screen.getByText('Writing', { exact: true })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Open Trends' })).toHaveAttribute('href', '/history?view=trends&start=2026-10-21&end=2026-10-23')
  await user.click(screen.getByRole('button', { name: /card 3 of 3/ }))
  expect(screen.getByText('08:00 – 08:45')).toBeVisible()
  expect(screen.getByText('Summary')).toBeVisible()
})

it('keeps a gateway failure in the device queue instead of submitting a new command', async () => {
  const request = vi.fn().mockResolvedValueOnce(new Response('<html>Proxy error</html>', { status: 502 }))
  vi.stubGlobal('fetch', request)
  await view().send('Read my day')
  expect(await screen.findByText(/Saved on this device · Waiting for connection/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  expect(request).toHaveBeenCalledOnce()
})

it('allows retry after rejection and keeps a lost acknowledgement in the device queue', async () => {
  const request = vi.fn(reply(['text_delta', { text: 'Recovered' }], ['completed']))
    .mockResolvedValueOnce(new Response(null, { status: 409 }))
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
  vi.stubGlobal('fetch', request)
  const { user, send } = view()
  await send('Read my day')
  expect(await screen.findByText('Could not start Assistant (HTTP 409). Please retry.')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText(/Saved on this device · Waiting for connection/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  const requests = request.mock.calls.map(([, init]) => JSON.parse(String(init.body)))
  expect(requests.map(request => request.message)).toEqual(['Read my day', 'Read my day'])
  expect(new Set(requests.map(request => request.run_id)).size).toBe(2)
  expect(fetchVoid).not.toHaveBeenCalled()
})

it('shows tool progress, stops the active run, and keeps interrupted output in the transcript', async () => {
  const stream = openStream()
  const request = vi.fn(stream.request)
  vi.stubGlobal('fetch', request)
  const { user, send } = view()
  await send('Compare my day')
  await act(() => stream.emit(['started'], ['tool_started']))
  expect(screen.getByRole('status')).toHaveTextContent('Reading Timebox data')
  await act(() => stream.emit(['tool_completed'], ['text_delta', { text: 'Partial answer' }]))
  expect(screen.getByRole('status')).toHaveTextContent('Thinking')
  const { run_id } = JSON.parse(String(request.mock.calls[0][1].body))
  vi.mocked(fetchVoid).mockImplementationOnce(async () => stream.emit(['stopped']))
  await user.click(screen.getByRole('button', { name: 'Stop' }))
  expect(await screen.findByText('Response stopped.')).toBeVisible()
  expect(screen.getByText('Partial answer')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled()
  expect(fetchVoid).toHaveBeenCalledWith(`/assistant/conversations/conversation/runs/${run_id}/stop`, { method: 'POST', body: '{}' })
})

it('repeats a lost acknowledgement before sending again and closes the old conversation on reset', async () => {
  const request = vi.fn(reply(['text_delta', { text: 'Saved reply' }], ['completed']))
  vi.stubGlobal('fetch', request)
  const { user, send } = view()
  await send('First message')
  expect(await screen.findByText('Saved reply')).toBeVisible()
  const { run_id } = JSON.parse(String(request.mock.calls[0][1].body))
  const ackPath = `/assistant/conversations/conversation/runs/${run_id}/ack`
  vi.mocked(fetchVoid).mockRejectedValueOnce(new Error('Acknowledgement was lost'))
  await send('Second message')
  expect(await screen.findByRole('alert')).toHaveTextContent('Acknowledgement was lost')
  expect(request).toHaveBeenCalledTimes(1)
  await user.click(screen.getByRole('button', { name: 'Retry' }))
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2))
  expect(fetchVoid).toHaveBeenNthCalledWith(1, ackPath, { method: 'POST', body: '{}' })
  expect(fetchVoid).toHaveBeenNthCalledWith(2, ackPath, { method: 'POST', body: '{}' })
  await user.click(screen.getByRole('button', { name: 'New conversation' }))
  await waitFor(() => expect(screen.queryByText('First message')).not.toBeInTheDocument())
  expect(fetchVoid).toHaveBeenLastCalledWith('/assistant/conversations/conversation', { method: 'DELETE' })
  vi.mocked(fetchJson).mockResolvedValueOnce({ conversation_id: 'replacement' })
  await send('A new question')
  expect(fetchJson).toHaveBeenLastCalledWith('/assistant/conversations', expect.objectContaining({ method: 'POST' }))
  expect(request.mock.calls[2][0]).toMatch(/\/assistant\/conversations\/replacement\/messages$/)
})

it('renders Markdown structure while blocking raw HTML, image loads, and dangerous link URLs', () => {
  render(<MarkdownAnswer answer={`## Notes

1. **Bold** and *italic* with \`inline\`

\`\`\`text
a block of code
\`\`\`

[Example](https://example.com) [Bad link](javascript:alert%281%29)

| Task | Minutes |
| ---- | ------- |
| Gym  | 45      |

![tracking pixel](https://example.com/pixel.gif)

<script>raw script</script>`} />)
  expect(screen.getByRole('heading', { name: 'Notes' })).toBeVisible()
  expect(screen.getByRole('listitem')).toContainElement(screen.getByText('Bold', { selector: 'strong' }))
  expect(screen.getByText('italic', { selector: 'em' })).toBeVisible()
  expect(screen.getByText('inline', { selector: 'code' })).toBeVisible()
  expect(screen.getByText('a block of code', { selector: 'pre code' })).toBeVisible()
  expect(within(screen.getByRole('table')).getByRole('cell', { name: '45' })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Example' })).toHaveAttribute('href', 'https://example.com')
  expect(screen.getByText('Bad link').getAttribute('href')).not.toMatch(/javascript:/i)
  expect(screen.queryByText('raw script')).not.toBeInTheDocument()
  expect(screen.queryByRole('img')).not.toBeInTheDocument()
})

it('resets an attempt\'s text and cards while keeping its proposal', async () => {
  const stream = openStream()
  vi.mocked(fetchJson).mockImplementation(async (_path, init) => ({ attempts: [], id: init?.method === 'POST' ? ids.conversation : null }))
  vi.spyOn(crypto, 'randomUUID').mockReturnValueOnce(ids.run as ReturnType<typeof crypto.randomUUID>)
  vi.stubGlobal('fetch', stream.request)
  await view().send('Review my tasks')
  const proposal: Record<string, unknown> = taskProposalPayload()
  delete proposal.run_id
  delete proposal.sequence
  await act(() => stream.emit(['task_proposal', proposal], ['task_card', taskCard], ['text_delta', { text: 'Discard this answer' }]))
  expect(screen.getByText('Discard this answer')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Saved Tasks' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Confirm completion' })).toBeNull()
  await act(() => stream.emit(['answer_reset'], ['text_delta', { text: 'Final answer' }], ['completed']))
  expect(screen.queryByText('Discard this answer')).toBeNull()
  expect(screen.queryByRole('heading', { name: 'Saved Tasks' })).toBeNull()
  expect(screen.getByText('Final answer')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Confirm completion' })).toBeEnabled()
})

it('acknowledges an unseen voice turn and retires its review on cancellation', async () => {
  const voice = {
    run_id: 'voice', status: 'completed', acknowledged: false, question: 'Tick Walk', answer: 'Review the Habit change.',
    cards: [], task_proposals: [], domain_proposals: [{
      schema_version: 1, proposal_id: ids.refreshed, conversation_id: ids.conversation, run_id: 'voice',
      kind: 'habit_ticks', applier: 'server', status: 'pending', title: 'Tick Walk', changes: [{ summary: 'Walk today' }],
      proposed_at: snapshot.read_at, expires_at: '2099-01-01T00:00:00Z',
    }],
  }
  const saved = { conversation_id: ids.conversation, closed_at: null, attempts: [] }
  vi.mocked(fetchJson).mockResolvedValueOnce({ id: ids.conversation }).mockResolvedValueOnce(saved)
    .mockResolvedValueOnce({ ...saved, attempts: [voice] })
  vi.stubGlobal('fetch', reply(['started'], ['text_delta', { text: 'Habit review dismissed.', dismissed_proposal_id: ids.refreshed }], ['completed']))
  await view().send('Cancel that')
  expect(await screen.findByText('Habit review dismissed.')).toBeVisible()
  expect(fetchVoid).toHaveBeenCalledWith(`/assistant/conversations/${ids.conversation}/runs/voice/ack`, { method: 'POST', body: '{}' })
  expect(screen.getByText('Dismissed.')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Confirm' })).toBeNull()
})

it('answers a structured question once and includes its run in the follow-up', async () => {
  const ask_user = { prompt: 'Which workout?', kind: 'single', options: ['Run', 'Gym'], recommended: 'Gym' }
  const request = vi.fn(reply(['started'], ['text_delta', { text: 'Got it.' }], ['completed']))
    .mockImplementationOnce(reply(['started'], ['text_delta', { text: ask_user.prompt, ask_user }], ['completed']))
  vi.stubGlobal('fetch', request)
  const { user, send } = view()
  await send('Move my workout')
  await user.click(await screen.findByRole('button', { name: 'Gym (recommended)' }))
  expect(await screen.findByText('Got it.')).toBeVisible()
  expect(JSON.parse(String(request.mock.calls[1][1].body))).toMatchObject({
    message: 'Gym', reply_to: JSON.parse(String(request.mock.calls[0][1].body)).run_id,
  })
  expect(screen.queryByRole('button', { name: 'Run' })).toBeNull()
})

it('cancels a structured question with Cancel and omits Skip', async () => {
  const ask_user = { prompt: 'Which workout?', kind: 'single', options: ['Run', 'Gym'], recommended: 'Gym' }
  const request = vi.fn(reply(['started'], ['text_delta', { text: 'Request cancelled.' }], ['completed']))
    .mockImplementationOnce(reply(['started'], ['text_delta', { text: ask_user.prompt, ask_user }], ['completed']))
  vi.stubGlobal('fetch', request)
  const { user, send } = view()
  await send('Move my workout')
  const cancel = await screen.findByRole('button', { name: 'Cancel' })
  expect(screen.queryByRole('button', { name: 'Skip' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Cancel request' })).toBeNull()
  await user.click(cancel)
  expect(await screen.findByText('Request cancelled.')).toBeVisible()
  expect(JSON.parse(String(request.mock.calls[1][1].body))).toMatchObject({
    message: 'Cancel request', reply_to: JSON.parse(String(request.mock.calls[0][1].body)).run_id,
  })
  expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull()
})
