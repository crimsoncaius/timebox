import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { fetchJson } from '../../lib/api/client'
import { AssistantHost } from './AssistantHost'
import { assistantNavigationPath, captureAssistantScreen } from './assistantScreen'

vi.mock('../../components/Layout', () => ({ Layout: ({ children }: { children: React.ReactNode }) => <main>{children}</main> }))
vi.mock('../../lib/api/client', async original => ({ ...await original<object>(), fetchJson: vi.fn(), fetchVoid: vi.fn() }))

function CurrentRoute() {
  const { pathname, search } = useLocation()
  return <output aria-label="Current route">{pathname + search}</output>
}

function renderRoutes(path: string) {
  render(<MemoryRouter initialEntries={[path]}>
    <CurrentRoute />
    <Routes>
      <Route path="/day/:date" element={<main><div data-ready-task-id="8"><button aria-pressed="true"><span>Ready Task</span></button></div></main>} />
      <Route path="/battle-plan" element={<main><article data-task-id="9"><h3>Visible Task</h3></article><article hidden data-task-id="10"><h3>Hidden Task</h3></article></main>} />
      <Route path="/habits" element={<main><table aria-label="Weekly habits"><tbody>
        <tr><td><time dateTime="2026-12-07" /><time dateTime="2026-12-11" aria-current="date" /></td></tr>
        <tr data-habit-id="11"><th data-habit-label>Walk</th></tr>
        <tr data-habit-id="11:12"><th data-habit-label>Stretch</th></tr>
        <tr hidden data-habit-id="11:13"><th data-habit-label>Hidden item</th></tr>
      </tbody></table></main>} />
      <Route path="/assistant" element={null} />
    </Routes>
    <Link to="/battle-plan?task=9">Open Tasks</Link>
    <AssistantHost />
  </MemoryRouter>)
}

function startStream() {
  let controller: ReadableStreamDefaultController<Uint8Array>
  let runId: string
  let sequence = 0
  const request = vi.fn(async (_url: string, init: RequestInit) => {
    runId = JSON.parse(String(init.body)).run_id
    return new Response(new ReadableStream<Uint8Array>({ start(value) { controller = value } }))
  })
  vi.stubGlobal('fetch', request)
  return { request, emit(kind: string, data = {}) {
    controller.enqueue(new TextEncoder().encode(`event: ${kind}\ndata: ${JSON.stringify({ run_id: runId, sequence: ++sequence, ...data })}\n\n`))
  } }
}

async function send(user: ReturnType<typeof userEvent.setup>, question: string) {
  await user.type(screen.getByRole('textbox', { name: 'Message Assistant' }), question)
  await user.click(screen.getByRole('button', { name: 'Send →' }))
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.unstubAllGlobals()
  localStorage.clear()
  vi.mocked(fetchJson).mockImplementation(async (path, init) => {
    if (path.includes('quick-failures') || path.startsWith('/change-history')) return { items: [], next_before: null }
    if (path.includes('/reviews')) return { items: [], next_before: null, unchecked_count: 0, timezone: 'UTC', task_types: [] }
    return { attempts: [], id: init?.method === 'POST' ? 'conversation' : null }
  })
})

it('opens on Day, sends visible context, and keeps the same stream across routes and Review', async () => {
  const user = userEvent.setup()
  const stream = startStream()
  renderRoutes('/day/2026-12-11')
  expect(fetchJson).not.toHaveBeenCalled()
  await user.keyboard('{Control>}{Shift>}k{/Shift}{/Control}')
  expect(screen.getByRole('dialog', { name: 'Assistant' })).toBeVisible()
  expect(screen.getByRole('textbox', { name: 'Message Assistant' })).toHaveFocus()
  await send(user, 'What is on this day?')
  await waitFor(() => expect(stream.request).toHaveBeenCalledTimes(1))
  const { body, signal } = stream.request.mock.calls[0][1]
  expect(JSON.parse(String(body)).screen).toEqual({ page: 'day', date: '2026-12-11', tasks: [{ id: '8', label: 'Ready Task' }], selected_ids: ['8'] })

  const panel = screen.getByRole('dialog', { name: 'Assistant' })
  fireEvent(panel, new Event('cancel', { cancelable: true }))
  await user.click(screen.getByRole('link', { name: 'Open Tasks' }))
  await user.keyboard('{Control>}{Shift>}k{/Shift}{/Control}')
  await user.click(screen.getByRole('link', { name: 'Open conversation' }))
  await user.click(screen.getByRole('button', { name: 'Review' }))
  expect(screen.getByRole('status', { name: 'Current route' })).toHaveTextContent('/assistant?view=review')
  expect(signal?.aborted).toBe(false)
  await act(async () => {
    stream.emit('text_delta', { text: 'The response finished on Review.' })
    stream.emit('completed')
  })
  await user.keyboard('{Meta>}{Shift>}k{/Shift}{/Meta}')
  expect(screen.getByRole('status', { name: 'Current route' })).toHaveTextContent(/^\/assistant$/)
  expect(screen.getByText('The response finished on Review.')).toBeVisible()
  expect(screen.getByRole('textbox', { name: 'Message Assistant' })).toHaveFocus()
  expect(stream.request).toHaveBeenCalledTimes(1)
})

it.each([
  ['chronicle', '/history?date=2026-11-18'],
  ['goals', '/time-goals?week=2026-11-18'],
])('keeps the date when navigating to %s and sending its context', (page, path) => {
  const date = '2026-11-18'
  expect(assistantNavigationPath({ page, date })).toBe(path)
  expect(captureAssistantScreen(new URL(path, 'http://localhost'))).toEqual({ page, date })
  expect(assistantNavigationPath({ page, date: '2026-11-31' })).toBeUndefined()
})

it('renders a direct Review link and switches the URL to Conversation', async () => {
  const user = userEvent.setup()
  renderRoutes('/assistant?view=review')
  expect(await screen.findByText('No recorded activities to review')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Needs review' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.queryByRole('textbox', { name: 'Message Assistant' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Conversation' }))
  expect(screen.getByRole('status', { name: 'Current route' })).toHaveTextContent(/^\/assistant$/)
  expect(screen.getByRole('textbox', { name: 'Message Assistant' })).toBeVisible()
})

it.each([
  ['/battle-plan?task=9', { page: 'battle_plan', tasks: [{ id: '9', label: 'Visible Task' }], selected_ids: ['9'] }],
  ['/habits', { page: 'habits', date: '2026-12-11', habits: [{ id: '11', label: 'Walk' }, { id: '11:12', label: 'Stretch' }] }],
])('sends visible screen IDs from %s and follows navigation after the run completes', async (path, expected) => {
  const user = userEvent.setup()
  const stream = startStream()
  renderRoutes(path)
  await user.keyboard('{Control>}{Shift>}k{/Shift}{/Control}')
  await send(user, 'Open yesterday in Day')
  await waitFor(() => expect(stream.request).toHaveBeenCalledTimes(1))
  expect(JSON.parse(String(stream.request.mock.calls[0][1].body)).screen).toEqual(expected)
  await act(async () => {
    stream.emit('text_delta', { text: 'Day 2026-12-10' })
    stream.emit('navigation', { page: 'day', date: '2026-12-10' })
  })
  expect(screen.getByRole('status', { name: 'Current route' })).toHaveTextContent(path)
  await act(async () => stream.emit('completed'))
  expect(screen.getByRole('status', { name: 'Current route' })).toHaveTextContent('/day/2026-12-10')
  expect(screen.queryByRole('dialog', { name: 'Assistant' })).toBeNull()
})

it('queues a second Send with a fresh identity before the first response completes', async () => {
  const user = userEvent.setup()
  const stream = startStream()
  renderRoutes('/assistant')
  await send(user, 'First')
  await waitFor(() => expect(stream.request).toHaveBeenCalledOnce())
  const first = JSON.parse(String(stream.request.mock.calls[0][1].body))
  expect(first.background_v1).toBe(true)
  await send(user, 'Second')
  const payload = vi.mocked(fetchJson).mock.calls.find(([path, init]) =>
    path === '/assistant/commands' && init?.method === 'POST')?.[1]?.body
  const second = JSON.parse(String(payload))
  expect(second).toMatchObject({ conversation_id: 'conversation', message: 'Second', tracking_mode: 'account', screen: { page: 'assistant' } })
  expect(second.run_id).not.toBe(first.run_id)
  expect(screen.getByRole('textbox', { name: 'Message Assistant' })).toHaveValue('')
  expect(stream.request.mock.calls[0][1].signal?.aborted).toBe(false)
  await act(async () => {
    stream.emit('text_delta', { text: 'First answer' })
    stream.emit('completed')
  })
})
