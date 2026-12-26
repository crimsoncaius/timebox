import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TodayPage } from './TodayPage'
import { ReadinessCoordinator } from '../readiness/readinessCoordinator'
import { ReadinessProvider } from '../readiness/ReadinessProvider'
import { api, type BlockLane, type DayRead, type TimeBlock } from '../../lib/api'

/** Where 8 AM sits on the whole-day timeline at the default slot height. */
const EIGHT_AM_PX = 480 / 30 * 46

// The page is tested against a stubbed Activity repository: the journal, its
// outbox and its conflict handling have their own tests in features/activity.
// `activityFake.snapshot` stays null by default, so `day` is the plain API day;
// a test that needs projected Actuals opts in by setting it.
const activityFake = {
  snapshot: null as unknown,
  pending: false,
  error: null as string | null,
  correct: vi.fn(async () => true),
  refresh: vi.fn(async () => {}),
  listeners: new Set<() => void>(),
  // useSyncExternalStore requires a referentially stable snapshot between changes.
  cached: { snapshot: null as unknown, pending: false, error: null as string | null },
  read() {
    const { snapshot, pending, error } = this
    if (this.cached.snapshot !== snapshot || this.cached.pending !== pending || this.cached.error !== error) {
      this.cached = { snapshot, pending, error }
    }
    return this.cached
  },
  emit() { this.listeners.forEach((listener) => listener()) },
  reset() {
    this.snapshot = null
    this.pending = false
    this.error = null
    this.cached = { snapshot: null, pending: false, error: null }
    this.correct = vi.fn(async () => true)
    this.refresh = vi.fn(async () => {})
    this.listeners.clear()
  },
}

const activityRepositoryStub = {
  subscribe: (listener: () => void) => {
    activityFake.listeners.add(listener)
    return () => activityFake.listeners.delete(listener)
  },
  getSnapshot: () => activityFake.read(),
  now: () => Date.parse('2026-06-01T12:00:00Z'),
  refresh: (...args: unknown[]) => activityFake.refresh(...args as []),
  correct: (...args: unknown[]) => activityFake.correct(...args as []),
  get state() { return { pending: activityFake.pending, error: activityFake.error } },
}

vi.mock('../activity/activityRepository', async (original) => ({
  ...await original<object>(),
  getActivityRepository: () => activityRepositoryStub,
}))

// The tracking controls have their own suite; the page only needs them to mount.
vi.mock('../activity/ActivityTracking', () => ({ ActivityTracking: () => null }))

function jsonResponse(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const dayPayload = {
  id: 1,
  date: '2026-06-01',
  created_at: '',
  updated_at: '',
  meta: { timezone: 'UTC', today: '2026-06-01', server_now_iso: '2026-06-01T12:00:00Z' },
  time_blocks: [
    {
      id: 10,
      lane: 'planned' as const,
      task_type_id: 1,
      task_type: { id: 1, name: 'alpha', created_at: '', updated_at: '' },
      task_id: 77,
      task: { id: 77, title: 'Write launch narrative', status: 'open' as const, task_type_id: 1 },
      note: null,
      start_minute: 480,
      end_minute: 510,
      created_at: '',
      updated_at: '',
    },
    {
      id: 11,
      lane: 'planned' as const,
      task_type_id: 2,
      task_type: { id: 2, name: 'beta', created_at: '', updated_at: '' },
      note: null,
      start_minute: 540,
      end_minute: 570,
      created_at: '',
      updated_at: '',
    },
  ],
  actual_blocks: [],
}

const taskTypes = [
  { id: 1, name: 'alpha', created_at: '', updated_at: '' },
  { id: 2, name: 'beta', created_at: '', updated_at: '' },
]

async function openDraft(lane: BlockLane) {
  render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
  const timeline = await screen.findByTestId('day-timeline')
  const column = timeline.querySelector(`[data-day-lane="${lane}"]`)!
  fireEvent.click(column, { clientY: EIGHT_AM_PX + 185 }) // 10:00
  const editor = within(screen.getByRole('complementary', { name: 'Block details' }))
  return {
    column, editor,
    name: editor.getByLabelText(lane === 'planned' ? 'Name' : 'Block Name (optional)'),
    note: editor.getByLabelText('Note'),
    type: editor.getByRole('combobox', { name: /Task type/i }),
  }
}

function dragDraft(control: string, fromMinute: number, toMinute: number) {
  HTMLElement.prototype.setPointerCapture = vi.fn()
  HTMLElement.prototype.releasePointerCapture = vi.fn()
  const start = screen.getByRole('button', { name: control })
  const pointer = (minute: number) => ({ pointerId: 1, button: 0, clientY: Math.round(minute * 46 / 30) })
  fireEvent.pointerDown(start, pointer(fromMinute))
  fireEvent.pointerMove(window, pointer(toMinute))
  fireEvent.pointerUp(window, pointer(toMinute))
}

describe('TodayPage inspector rail', () => {
  const originalSetPointerCapture = HTMLElement.prototype.setPointerCapture
  const originalReleasePointerCapture = HTMLElement.prototype.releasePointerCapture
  const originalFetch = globalThis.fetch
  let standaloneActual: Record<string, unknown> | null = null
  let readySaveGate: Promise<void> | null = null
  let recordingCalls = 0

  beforeEach(() => {
    localStorage.clear()
    activityFake.reset()
    standaloneActual = null
    readySaveGate = null
    recordingCalls = 0
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/google-calendar')) return Promise.resolve(jsonResponse({ configured: false, connected: false, account: null, selected: [], calendars: [], last_success: null, error: null, timezone: 'UTC', occurrences: [] }))
      if (url.includes('/planned-blocks/10/record-actual-as-planned') && method === 'POST') {
        if (recordingCalls++ > 0) return Promise.resolve(jsonResponse({ status: 'already_recorded', actual_block: { id: 12 }, undo_token: null }, 201))
        return Promise.resolve(jsonResponse({ status: 'recorded', actual_block: { id: 12 }, undo_token: 'record-undo' }, 201))
      }
      if (url.includes('/actual-blocks/start') && method === 'POST') {
        return Promise.resolve(jsonResponse({
          id: 40, task_type_id: 1, task_type: taskTypes[0], task_id: 77,
          task: { id: 77, title: 'Write launch narrative', status: 'open', task_type_id: 1 },
          note: null, planned_block_id: 10, start_at: '2026-06-01T12:00:00Z', end_at: null,
          created_at: '', updated_at: '',
        }, 201))
      }
      if (url.includes('/actual-blocks/40/finish') && method === 'POST') return Promise.resolve(jsonResponse({}))
      if (url.includes('/tasks/78') && method === 'PATCH') {
        const body = JSON.parse(String(init?.body)) as { ready_to_plan: boolean }
        const respond = () => jsonResponse({ id: 78, title: 'Plan untyped report', ready_to_plan: body.ready_to_plan })
        return readySaveGate ? readySaveGate.then(respond) : Promise.resolve(respond())
      }
      if (url.endsWith('/actual-blocks') && method === 'POST') {
        const body = JSON.parse(String(init?.body)) as {
          name: string | null
          note: string | null
          start_at: string
          end_at: string
        }
        standaloneActual = {
          id: 41,
          task_type_id: 3,
          task_type: { id: 3, name: 'unspecified', created_at: '', updated_at: '' },
          task_id: null,
          task: null,
          name: body.name,
          note: body.note,
          planned_block_id: null,
          start_at: body.start_at,
          end_at: body.end_at,
          created_at: '',
          updated_at: '',
        }
        return Promise.resolve(jsonResponse(standaloneActual, 201))
      }
      if (url.includes('/days/2026-06-01') && !url.includes('/blocks')) {
        return Promise.resolve(jsonResponse({
          ...dayPayload,
          actual_blocks: standaloneActual == null
            ? []
            : [{ actual_block: standaloneActual, start_minute: 510, end_minute: 540 }],
        }))
      }
      if (url.includes('/days/2026-06-01/blocks') && method === 'POST') {
        const body = JSON.parse(String(init?.body)) as {
          task_id: number
          task_type_id?: number
          start_minute: number
          end_minute: number
        }
        return Promise.resolve(jsonResponse({
          ...dayPayload,
          time_blocks: [
            ...dayPayload.time_blocks,
            {
              id: 12,
              lane: 'planned',
              task_id: body.task_id,
              task_type_id: body.task_type_id ?? (body.task_id === 79 ? 1 : 3),
              task_type: body.task_id === 79
                ? taskTypes[0]
                : { id: 3, name: 'unspecified', created_at: '', updated_at: '' },
              note: null,
              start_minute: body.start_minute,
              end_minute: body.end_minute,
              created_at: '',
              updated_at: '',
            },
          ],
        }))
      }
      if (url.includes('/task-types') && method === 'POST') {
        return Promise.resolve(jsonResponse({ id: 3, name: 'unspecified', created_at: '', updated_at: '' }))
      }
      if (url.includes('/task-types') && !url.match(/\/task-types\/\d/)) {
        return Promise.resolve(jsonResponse(taskTypes))
      }
      if (url.includes('/tasks?state=active')) {
        return Promise.resolve(jsonResponse({
          timezone: 'UTC',
          server_now_iso: '2026-06-01T12:00:00Z',
          items: [
            {
              id: 77,
              title: 'Write launch narrative',
              status: 'open',
              recurrence_kind: 'scheduled',
              ready_to_plan: true,
              task_type_id: 1,
              task_type: taskTypes[0],
              subtasks: [],
              session_tasks: [{
                id: 79,
                title: 'Gym · Session 1',
                recurrence_kind: 'quota_session',
                ready_to_plan: true,
                task_type_id: 1,
                task_type: taskTypes[0],
                status: 'open',
                subtasks: [],
              }],
            },
            {
              id: 78,
              title: 'Plan untyped report',
              status: 'open',
              recurrence_kind: 'scheduled',
              ready_to_plan: true,
              task_type_id: null,
              task_type: null,
              subtasks: [],
            },
          ],
        }))
      }
      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-06-01', timezone: 'UTC' }),
        )
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch
  })

  afterEach(() => {
    localStorage.clear()
    globalThis.fetch = originalFetch
    HTMLElement.prototype.setPointerCapture = originalSetPointerCapture
    HTMLElement.prototype.releasePointerCapture = originalReleasePointerCapture
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it.each(['planned', 'actual'] as const)('keeps the %s draft through a move and both resizes, then creates it at the adjusted time', async lane => {
    const { editor, name, note, type } = await openDraft(lane)
    const values = { name: 'Field visit', note: 'Bring the plans' }
    fireEvent.change(name, { target: { value: values.name } })
    fireEvent.change(note, { target: { value: values.note } })
    if (lane === 'planned') {
      fireEvent.click(editor.getByRole('button', { name: 'Plan untyped report' }))
      fireEvent.change(type, { target: { value: 'site/visit' } })
      fireEvent.click(editor.getByRole('option', { name: /Create .*Site.*Visit/i }))
    } else {
      fireEvent.click(type)
      fireEvent.click(editor.getByRole('option', { name: 'beta' }))
    }
    const laneLabel = lane === 'planned' ? 'Planned' : 'Actual'
    dragDraft(`Move draft ${lane} block`, 615, 645)
    dragDraft(`Resize draft block start (${laneLabel})`, 630, 620)
    dragDraft(`Resize draft block end (${laneLabel})`, 660, 675)
    expect(name).toBeInTheDocument()
    expect(name).toHaveValue(values.name)
    expect(note).toHaveValue(values.note)
    expect(type).toHaveValue(lane === 'planned' ? 'site/visit' : 'beta')
    fireEvent.click(editor.getByRole('button', { name: 'Create block' }))
    await waitFor(() => expect(screen.queryByTestId('draft-block')).toBeNull())
    if (lane === 'planned') {
      const request = vi.mocked(fetch).mock.calls.find(([url, init]) => String(url).endsWith('/blocks') && init?.method === 'POST')
      expect(JSON.parse(String(request?.[1]?.body))).toEqual({
        ...values, lane, task_id: 78, task_type_path: 'site/visit', start_minute: 620, end_minute: 675,
      })
    } else {
      expect(activityFake.correct).toHaveBeenCalledExactlyOnceWith('add', null, expect.objectContaining({
        ...values, task_type_id: 2, start_at: '2026-06-01T10:20:00.000Z', end_at: '2026-06-01T11:15:00.000Z',
      }))
    }
  })

  it.each(['planned', 'actual'] as const)('starts a separate %s draft when a new slot replaces a discarded one', async lane => {
    const discard = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    const { column, editor, name, note, type } = await openDraft(lane)
    fireEvent.change(name, { target: { value: 'First' } })
    fireEvent.change(note, { target: { value: 'Old notes' } })
    fireEvent.change(type, { target: { value: 'Design' } })
    fireEvent.click(editor.getByRole('option', { name: /Create .*Design/i }))
    fireEvent.click(column, { clientY: EIGHT_AM_PX + 231 })
    expect(name).toHaveValue('First')
    fireEvent.click(column, { clientY: EIGHT_AM_PX + 231 })
    expect(discard).toHaveBeenCalledTimes(2)
    expect(editor.getByLabelText(lane === 'planned' ? 'Name' : 'Block Name (optional)')).toHaveValue('')
    expect(editor.getByLabelText('Note')).toHaveValue('')
    expect(editor.getByRole('combobox', { name: /Task type/i })).toHaveValue('')
  })

  it.each(['button', 'Task Type'])('saves later typing after slow Planned creation by %s without reporting Saved early', async trigger => {
    const original = { name: 'Morning routine', note: 'Old note' }
    const latest = { name: 'Train for race', note: 'New route' }
    const created = { ...dayPayload.time_blocks[1]!, ...original, id: 12, start_minute: 600, end_minute: 630 }
    let saved: TimeBlock = created
    const read = () => ({ ...dayPayload, time_blocks: [...dayPayload.time_blocks, saved] })
    let finishCreate!: () => void
    const create = vi.spyOn(api, 'createBlock').mockImplementation(() => new Promise(resolve => { finishCreate = () => resolve(read()) }))
    let finishPatch!: () => void
    const gate = new Promise<void>(resolve => { finishPatch = resolve })
    const patch = vi.spyOn(api, 'patchBlock').mockImplementation(async (_date, _id, values) => {
      await gate
      saved = { ...saved, ...values }
      return read()
    })
    const { editor, name, note, type } = await openDraft('planned')
    fireEvent.change(name, { target: { value: original.name } })
    fireEvent.change(note, { target: { value: original.note } })
    if (trigger === 'button') fireEvent.click(editor.getByRole('button', { name: 'Create block' }))
    else {
      fireEvent.click(type)
      fireEvent.click(editor.getByRole('option', { name: 'beta' }))
    }
    expect(create).toHaveBeenCalledExactlyOnceWith(dayPayload.date, expect.objectContaining(original))
    expect(type).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Move draft planned block' })).toBeDisabled()
    expect(editor.getByText('Saving…')).toBeVisible()
    fireEvent.change(name, { target: { value: latest.name } })
    fireEvent.change(note, { target: { value: latest.note } })
    fireEvent.focus(note)
    await act(async () => finishCreate())
    expect(editor.getByLabelText('Name')).toHaveValue(latest.name)
    expect(editor.getByLabelText('Note')).toHaveValue(latest.note)
    expect(editor.queryByText('Saved')).toBeNull()
    await waitFor(() => expect(patch).toHaveBeenCalled())
    expect(editor.queryByText('Saved')).toBeNull()
    await act(async () => finishPatch())
    await editor.findByText('Saved')
    expect(saved).toMatchObject(latest)
    expect(create).toHaveBeenCalledTimes(1)
    expect(patch.mock.calls.every(([date, id]) => date === dayPayload.date && id === 12)).toBe(true)
    expect(Object.assign({}, ...patch.mock.calls.map(([, , values]) => values))).toEqual(latest)
  })

  it('keeps editing the created plan when the server shifts a missing daylight-saving time', async () => {
    const created = { ...dayPayload.time_blocks[1]!, id: 12, name: 'Early train', note: null, start_minute: 660, end_minute: 690 }
    const next = { ...dayPayload, time_blocks: [...dayPayload.time_blocks, created] }
    const create = vi.spyOn(api, 'createBlock').mockResolvedValue(next)
    const { editor, name } = await openDraft('planned')
    fireEvent.change(name, { target: { value: 'Early train' } })
    fireEvent.click(editor.getByRole('button', { name: 'Create block' }))
    await editor.findByText('Saved')
    expect(screen.queryByTestId('draft-block')).toBeNull()
    expect(editor.queryByRole('alert')).toBeNull()
    expect(editor.getByLabelText('Name')).toHaveValue('Early train')
    expect(create).toHaveBeenCalledTimes(1)
  })

  it('retries a failed automatic create with the latest text and retries a failed follow-up on the same block', async () => {
    const { editor, name, note, type } = await openDraft('planned')
    const plan = { ...dayPayload.time_blocks[1]!, id: 12, start_minute: 630, end_minute: 660, name: 'Race', note: 'Map' }
    const day = { ...dayPayload, time_blocks: [...dayPayload.time_blocks, plan] }
    vi.spyOn(api, 'getDay').mockResolvedValue(day)
    let finishRetry!: () => void
    const create = vi.spyOn(api, 'createBlock').mockRejectedValueOnce(new Error('Could not create'))
      .mockImplementationOnce(() => new Promise(resolve => { finishRetry = () => resolve(day) }))
    const patch = vi.spyOn(api, 'patchBlock').mockRejectedValueOnce(new Error('Could not update'))
      .mockResolvedValueOnce({ ...day, time_blocks: [{ ...plan, note: null }] })
    fireEvent.change(name, { target: { value: 'Run' } })
    fireEvent.click(type)
    fireEvent.click(editor.getByRole('option', { name: 'beta' }))
    fireEvent.change(note, { target: { value: 'Map' } })
    expect(await editor.findByRole('alert')).toHaveTextContent('Could not create')
    fireEvent.change(name, { target: { value: 'Race' } })
    dragDraft('Move draft planned block', 615, 645)
    expect(type).toHaveValue('beta')
    expect(create).toHaveBeenCalledTimes(1)
    fireEvent.click(editor.getByRole('button', { name: 'Retry save' }))
    expect(create).toHaveBeenLastCalledWith(day.date, expect.objectContaining({
      name: 'Race', note: 'Map', task_type_id: 2, start_minute: 630, end_minute: 660,
    }))
    fireEvent.change(note, { target: { value: '' } })
    await act(async () => finishRetry())
    expect(await editor.findByRole('alert')).toHaveTextContent('Could not update')
    expect(editor.getByLabelText('Note')).toHaveValue('')
    expect(editor.getByText('Changes not saved')).toBeVisible()
    fireEvent.click(editor.getByRole('button', { name: 'Retry save' }))
    await editor.findByText('Saved')
    expect(create).toHaveBeenCalledTimes(2)
    expect(patch.mock.calls).toEqual([[day.date, 12, { note: null }], [day.date, 12, { note: null }]])
  })

  it('locks the submitted Actual draft, then keeps it editable after a journal failure', async () => {
    const { editor, name, note, type } = await openDraft('actual')
    let fail!: () => void
    activityFake.correct.mockImplementationOnce(() => new Promise(resolve => { fail = () => resolve(false) }))
    fireEvent.change(name, { target: { value: 'Bike ride' } })
    fireEvent.change(note, { target: { value: 'Hill route' } })
    fireEvent.change(type, { target: { value: 'sport/ride' } })
    fireEvent.click(editor.getByRole('option', { name: /Create .*sport.*ride/ }))
    fireEvent.change(editor.getByLabelText('Start time'), { target: { value: '10:05' } })
    fireEvent.change(editor.getByLabelText('End time'), { target: { value: '10:45' } })
    const submit = editor.getByRole('button', { name: 'Create block' })
    fireEvent.click(submit)
    expect(name).toBeDisabled()
    expect(note).toBeDisabled()
    expect(type).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Move draft actual block' })).toBeDisabled()
    await act(async () => fail())
    expect(editor.getByRole('alert')).toHaveTextContent('Your changes are kept')
    expect(name).toBeEnabled()
    dragDraft('Resize draft block end (Actual)', 630, 660)
    expect(editor.getByLabelText('Start time')).toHaveValue('10:05')
    expect(editor.getByLabelText('End time')).toHaveValue('11:00')
    fireEvent.change(note, { target: { value: 'Return via the river' } })
    fireEvent.click(submit)
    await waitFor(() => expect(screen.queryByTestId('draft-block')).toBeNull())
    expect(activityFake.correct).toHaveBeenCalledTimes(2)
    expect(activityFake.correct).toHaveBeenLastCalledWith('add', null, expect.objectContaining({
      name: 'Bike ride', note: 'Return via the river', task_type_path: 'sport/ride',
      start_at: '2026-06-01T10:05:00.000Z', end_at: '2026-06-01T11:00:00.000Z',
    }))
  })

  it('shows persistent empty rail then block details after selecting a block', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/day/2026-06-01']}>
        <Routes>
          <Route path="/day/:date" element={<TodayPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const rail = await screen.findByRole('complementary', { name: 'Block details' })
    const queue = within(rail).getByRole('region', { name: 'Ready to Plan tasks' })
    expect(within(rail).queryByLabelText('Task type', { exact: true })).not.toBeInTheDocument()

    await user.click(screen.getAllByRole('button', { name: /Edit planned block/i })[0]!)

    await expect(screen.findByLabelText('Task type', { exact: true })).resolves.toHaveValue('alpha')
    expect(within(rail).getByLabelText('Task type', { exact: true })).toBeInTheDocument()
    expect(within(rail).getByRole('region', { name: 'Ready to Plan tasks' })).toBe(queue)
  })

  it('shows daily totals and dismisses the anchored View without closing block details', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    expect(await screen.findByRole('group', { name: 'Day totals' })).toHaveTextContent('Planned 1hActual 0m')
    await user.click(screen.getAllByRole('button', { name: 'Edit planned block' })[0]!)
    const trigger = screen.getByRole('button', { name: 'View' })
    await user.click(trigger)
    const popover = screen.getByRole('dialog', { name: 'Day view' })
    expect(trigger).toHaveAttribute('aria-controls', popover.id)
    expect(popover.contains(document.activeElement)).toBe(true)
    await user.keyboard('{Escape}')
    expect(popover).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    expect(screen.getByRole('textbox', { name: 'Name' })).toBeInTheDocument()
  })

  it('creates the first plan from an empty Day without requiring a Task Type', async () => {
    const fallbackFetch = globalThis.fetch
    const neutralType = { id: 3, name: 'unspecified', created_at: '', updated_at: '' }
    let savedDay: DayRead = { ...dayPayload, time_blocks: [] }
    const submitted: Record<string, unknown>[] = []
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/task-types') return jsonResponse(savedDay.time_blocks.length ? [neutralType] : [])
      if (url.includes('/tasks?state=active')) return jsonResponse({ items: [], timezone: 'UTC', server_now_iso: dayPayload.meta.server_now_iso })
      if (url === '/api/days/2026-06-01') return jsonResponse(savedDay)
      if (url === '/api/days/2026-06-01/blocks' && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        submitted.push(body)
        savedDay = { ...savedDay, time_blocks: [{
          id: 12, lane: 'planned', task_type_id: neutralType.id, task_type: neutralType,
          task_id: null, name: String(body.name), note: null,
          start_minute: Number(body.start_minute), end_minute: Number(body.end_minute), created_at: '', updated_at: '',
        }] }
        return jsonResponse(savedDay, 201)
      }
      return fallbackFetch(input, init)
    })
    const user = userEvent.setup()
    const view = render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Create first plan' }))
    expect(screen.getByTestId('draft-block')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Name'), 'First focused plan')
    await user.click(screen.getByRole('button', { name: 'Create block' }))
    await waitFor(() => expect(view.container.querySelector('[data-block-id="12"]')).toHaveTextContent('First focused plan'))
    expect(submitted).toEqual([{ lane: 'planned', task_id: null, name: 'First focused plan', start_minute: 480, end_minute: 510 }])
    expect(savedDay.time_blocks[0].task_type.name).toBe('unspecified')
    expect(screen.queryByTestId('draft-block')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('keeps a focused Note draft when the earlier Block Name PATCH returns a full day', async () => {
    const fallbackFetch = globalThis.fetch
    let savedBlock = { ...dayPayload.time_blocks[0]!, name: 'Original name', note: 'Previously saved note' }
    const snapshot = () => ({ ...dayPayload, time_blocks: [savedBlock, dayPayload.time_blocks[1]!] })
    let releaseName!: () => void
    const nameResponse = new Promise<void>((resolve) => { releaseName = resolve })
    const patches: Record<string, unknown>[] = []
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/days/2026-06-01') return jsonResponse(snapshot())
      if (url === '/api/days/2026-06-01/blocks/10' && init?.method === 'PATCH') {
        const patch = JSON.parse(String(init.body))
        patches.push(patch)
        savedBlock = { ...savedBlock, ...patch }
        const response = jsonResponse(snapshot())
        if ('name' in patch) await nameResponse
        return response
      }
      return fallbackFetch(input, init)
    })
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    fireEvent.click((await screen.findAllByRole('button', { name: 'Edit planned block' }))[0]!)
    const rail = screen.getByRole('complementary', { name: 'Block details' })
    const name = within(rail).getByLabelText('Name')
    const note = within(rail).getByLabelText('Note')
    fireEvent.change(name, { target: { value: 'Renamed block' } })
    fireEvent.blur(name)
    fireEvent.focus(note)
    fireEvent.change(note, { target: { value: 'New note that should not disappear' } })
    expect(patches).toEqual([{ name: 'Renamed block' }])
    await act(async () => { releaseName() })
    expect(note).toHaveValue('New note that should not disappear')
    fireEvent.blur(note)
    await waitFor(() => expect(savedBlock.note).toBe('New note that should not disappear'))
    // The hidden responsive editor must not write its previously saved Note back.
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 500)) })
    expect(patches).toEqual([{ name: 'Renamed block' }, { note: 'New note that should not disappear' }])
  })

  it('preserves Note edits through responsive layout changes without a hidden editor saving over them', async () => {
    const fallbackFetch = globalThis.fetch
    let savedBlock = { ...dayPayload.time_blocks[0]!, note: 'Original note' }
    const snapshot = () => ({ ...dayPayload, time_blocks: [savedBlock, dayPayload.time_blocks[1]!] })
    const patches: { note?: string }[] = []
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === '/api/days/2026-06-01') return jsonResponse(snapshot())
      if (String(input) === '/api/days/2026-06-01/blocks/10' && init?.method === 'PATCH') {
        const patch = JSON.parse(String(init.body))
        patches.push(patch)
        savedBlock = { ...savedBlock, ...patch }
        return jsonResponse(snapshot())
      }
      return fallbackFetch(input, init)
    })
    let resize: (event: { matches: boolean }) => void = () => {}
    vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({
      matches: true,
      addEventListener: (_type: string, listener: typeof resize) => { resize = listener },
      removeEventListener: vi.fn(),
    }))
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    fireEvent.click((await screen.findAllByRole('button', { name: 'Edit planned block' }))[0]!)
    const desktop = screen.getByRole('complementary', { name: 'Block details' }).querySelector('textarea')!
    fireEvent.change(desktop, { target: { value: 'Desktop note before resize' } })
    fireEvent.blur(desktop)
    await waitFor(() => expect(savedBlock.note).toBe('Desktop note before resize'))
    act(() => { resize({ matches: false }) })
    const mobile = screen.getByRole('dialog').querySelector('textarea')!
    fireEvent.change(mobile, { target: { value: 'Latest mobile note' } })
    fireEvent.blur(mobile)
    await waitFor(() => expect(savedBlock.note).toBe('Latest mobile note'))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 1100)) })
    expect(patches).toEqual([{ note: 'Desktop note before resize' }, { note: 'Latest mobile note' }])
    expect(savedBlock.note).toBe('Latest mobile note')

    // A resize must carry an unsaved draft too, rather than remount from older server data.
    fireEvent.change(mobile, { target: { value: 'Unsaved note across resize' } })
    act(() => { resize({ matches: true }) })
    const nextDesktop = screen.getByRole('complementary', { name: 'Block details' }).querySelector('textarea')!
    expect(nextDesktop).toHaveValue('Unsaved note across resize')
    fireEvent.blur(nextDesktop)
    await waitFor(() => expect(savedBlock.note).toBe('Unsaved note across resize'))
  })

  it('selects a Ready to Plan task before placing it on the timeline', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/day/2026-06-01']}>
        <Routes>
          <Route path="/day/:date" element={<TodayPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const taskButtons = await screen.findAllByRole('button', { name: /Write launch narrative/ })
    await user.click(taskButtons[0]!)

    expect(screen.getByText(/is selected\. Choose a time/)).toHaveTextContent('Write launch narrative')
    expect(taskButtons[0]).toHaveAttribute('aria-pressed', 'true')
    expect(taskButtons[0]).toHaveAttribute('aria-pressed', 'true')
    await user.click(taskButtons[0]!)
  })

  it('stages different days, edits without overlap, and retries the entire plan after a conflict', async () => {
    const fallbackFetch = globalThis.fetch
    const nextDate = '2026-06-02'
    const requests: unknown[] = []
    let committed = false
    let releaseSave!: () => void
    const pendingSave = new Promise<void>(resolve => { releaseSave = resolve })
    const committedDay = { ...dayPayload, time_blocks: [...dayPayload.time_blocks, {
      ...dayPayload.time_blocks[0], id: 51, start_minute: 615, end_minute: 645,
    }] }
    const emptyNextDay = { ...dayPayload, date: nextDate, time_blocks: [] }
    const committedNextDay = { ...emptyNextDay, time_blocks: [{
      ...dayPayload.time_blocks[1], id: 52, task_id: 78, name: 'Plan untyped report', start_minute: 840, end_minute: 870,
    }] }
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === `/api/days/${nextDate}`) return jsonResponse(committed ? committedNextDay : emptyNextDay)
      if (url === '/api/days/plan' && init?.method === 'POST') {
        requests.push(JSON.parse(String(init.body)))
        if (requests.length === 1) return jsonResponse({ detail: 'Time was just planned on another device' }, 409)
        await pendingSave
        committed = true
        return jsonResponse({ days: [committedDay, committedNextDay] })
      }
      return fallbackFetch(input, init)
    })
    const user = userEvent.setup()
    const view = render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    const rail = () => within(screen.getByRole('complementary', { name: 'Block details' }))
    const selectTask = (name: string) => user.click(rail().getByRole('button', { name }))
    const placeAtTen = () => fireEvent.click(screen.getByTestId('planned-placement-target'), { clientY: 600 / 30 * 46 })
    await user.click(await screen.findByRole('button', { name: 'Plan mode' }))
    await selectTask('Write launch narrative')
    placeAtTen()
    await selectTask('Gym · Session 1')
    placeAtTen()
    expect(screen.getByRole('button', { name: 'Edit planning draft for Gym · Session 1, 10:30 – 11am' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Edit planning draft for Gym/ }))
    const editor = within(screen.getByRole('dialog', { name: 'Gym · Session 1' }))
    fireEvent.change(editor.getByLabelText('Start'), { target: { value: '10:15' } })
    await user.click(editor.getByRole('button', { name: 'Apply times' }))
    expect(editor.getByRole('alert')).toHaveTextContent('overlaps another plan')
    await user.click(editor.getByRole('button', { name: 'Remove draft' }))
    expect(rail().getByRole('button', { name: 'Gym · Session 1' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Next day' }))
    await waitFor(() => expect(screen.getByTestId('day-date')).toHaveTextContent(nextDate))
    expect(screen.queryByRole('button', { name: /^Edit planning draft for Write/ })).not.toBeInTheDocument()
    await selectTask('Plan untyped report')
    fireEvent.change(screen.getByLabelText('Placement time'), { target: { value: '14:00' } })
    await user.click(screen.getByRole('button', { name: 'Place task' }))
    const drafts = within(screen.getByRole('list', { name: 'Planning drafts' }))
    expect(drafts.getAllByRole('listitem')).toHaveLength(2)
    await user.click(drafts.getByRole('button', { name: /Write launch narrative/ }))
    const firstEditor = within(await screen.findByRole('dialog', { name: 'Write launch narrative' }))
    expect(screen.getByTestId('day-date')).toHaveTextContent('2026-06-01')
    fireEvent.change(firstEditor.getByLabelText('Start'), { target: { value: '10:15' } })
    fireEvent.change(firstEditor.getByLabelText('End'), { target: { value: '10:45' } })
    await user.click(firstEditor.getByRole('button', { name: 'Apply times' }))
    expect(vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)

    const payload = { placements: [
      { date: '2026-06-01', task_id: 77, start_minute: 615, end_minute: 645 },
      { date: nextDate, task_id: 78, start_minute: 840, end_minute: 870 },
    ] }
    await user.click(screen.getByRole('button', { name: 'Save plan' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Time was just planned on another device')
    expect(requests).toEqual([payload])
    expect(view.container.querySelector('[data-block-id="51"]')).not.toBeInTheDocument()
    expect(drafts.getAllByRole('listitem')).toHaveLength(2)

    await user.click(screen.getByRole('button', { name: 'Save plan' }))
    expect(screen.getByRole('button', { name: 'Saving plans…' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel planning' })).toBeDisabled()
    await act(async () => { releaseSave(); await pendingSave })
    expect(requests).toEqual([payload, payload])
    expect(view.container.querySelector('[data-block-id="51"]')).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Planning drafts' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Next day' }))
    await waitFor(() => expect(view.container.querySelector('[data-block-id="52"]')).toHaveTextContent('Plan untyped report'))
  })

  it('cancels planning drafts and restores quick task placement', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Plan mode' }))
    const chooseTask = () => user.click(within(screen.getByRole('complementary', { name: 'Block details' })).getByRole('button', { name: 'Plan untyped report' }))
    const place = () => fireEvent.click(screen.getByTestId('planned-placement-target'), { clientY: 600 / 30 * 46 })
    await chooseTask()
    place()
    await user.click(screen.getByRole('button', { name: 'Cancel planning' }))
    expect(screen.queryByRole('list', { name: 'Planning drafts' })).not.toBeInTheDocument()
    expect(vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)
    await chooseTask()
    place()
    await waitFor(() => expect(vi.mocked(fetch).mock.calls).toContainEqual([
      '/api/days/2026-06-01/blocks', expect.objectContaining({ method: 'POST',
        body: JSON.stringify({ lane: 'planned', task_id: 78, start_minute: 600, end_minute: 630 }),
      }),
    ]))
  })

  it('prefills a short Untracked Gap and records its exact bounds', async () => {
    const fallbackFetch = globalThis.fetch
    const start = '2026-06-01T08:30:20.123Z'
    const end = '2026-06-01T08:45:52.456Z'
    const projection = (id: number, start_minute: number, end_minute: number, start_at: string, end_at: string) => ({
      date: dayPayload.date, start_minute, end_minute, duration_minutes: end_minute - start_minute,
      actual_block: { id, start_at, end_at, task_type_id: 1, task_type: taskTypes[0], note: null, created_at: '', updated_at: '' },
    })
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => String(input) === '/api/days/2026-06-01'
      ? jsonResponse({ ...dayPayload, actual_blocks: [
        projection(41, 480, 510, '2026-06-01T08:00:00Z', start),
        projection(42, 525, 540, end, '2026-06-01T09:00:00Z'),
      ] }) : fallbackFetch(input, init))
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    const gapName = { name: 'Log untracked time, 8:30 – 8:45am, 15m' }
    await user.click(await screen.findByRole('button', { name: 'Plan mode' }))
    expect(screen.queryByRole('button', gapName)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel planning' }))
    await user.click(screen.getByRole('button', gapName))
    const form = within(screen.getByRole('form', { name: 'Add Actual Block' }))
    expect(form.getByLabelText('Start time')).toHaveValue('08:30')
    expect(form.getByLabelText('End time')).toHaveValue('08:45')
    expect(activityFake.correct).not.toHaveBeenCalled()
    await user.click(form.getByRole('button', { name: 'Create block' }))
    expect(activityFake.correct).toHaveBeenCalledWith('add', null, expect.objectContaining({ start_at: start, end_at: end }))
    expect(screen.queryByRole('form', { name: 'Add Actual Block' })).not.toBeInTheDocument()
  })

  it('explains future Actual placement without creating a block and still allows Planned drafts', async () => {
    const fallbackFetch = globalThis.fetch
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === '/api/days/2026-06-01'
        ? Promise.resolve(jsonResponse({ ...dayPayload, meta: { ...dayPayload.meta, today: '2026-05-31' } }))
        : fallbackFetch(input, init))
    const view = render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    await screen.findByTestId('day-timeline')
    fireEvent.click(view.container.querySelector('[data-day-lane="actual"]')!, { clientY: EIGHT_AM_PX + 47 })
    expect(screen.getByRole('alert')).toHaveTextContent('Actual time cannot be recorded in the future')
    expect(screen.queryByTestId('draft-block')).not.toBeInTheDocument()
    expect(activityFake.correct).not.toHaveBeenCalled()
    expect(vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)
    fireEvent.click(view.container.querySelector('[data-day-lane="planned"]')!, { clientY: EIGHT_AM_PX + 47 })
    expect(screen.getByTestId('draft-block')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it.each([
    ['end', 600, '2026-06-01T08:17:32.123Z', '2026-06-01T10:00:32.456Z'],
    ['start', 0, '2026-06-01T08:17:32.123Z', '2026-06-01T09:13:47.456Z'],
  ])('preserves exact Actual timestamps when resizing %s into a neighbor', async (edge, y, expectedStart, expectedEnd) => {
    const records = [
      { id: 40, start_minute: 480, end_minute: 497, start_at: '2026-06-01T08:00:00Z', end_at: '2026-06-01T08:17:32.123Z' },
      { id: 41, start_minute: edge === 'start' ? 510 : 497, end_minute: 553, start_at: edge === 'start' ? '2026-06-01T08:30:00Z' : '2026-06-01T08:17:32.123Z', end_at: '2026-06-01T09:13:47.456Z' },
      { id: 42, start_minute: 600, end_minute: 660, start_at: '2026-06-01T10:00:32.456Z', end_at: '2026-06-01T11:00:00Z' },
    ]
    const fallbackFetch = globalThis.fetch
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === '/api/days/2026-06-01'
        ? Promise.resolve(jsonResponse({ ...dayPayload, actual_blocks: records.map(r => ({
          start_minute: r.start_minute, end_minute: r.end_minute,
          actual_block: { ...r, task_type_id: 1, task_type: taskTypes[0], task_id: null, task: null,
            name: `Activity ${r.id}`, note: null, planned_block_id: null, created_at: '', updated_at: '' },
        })) })) : fallbackFetch(input, init))
    HTMLElement.prototype.setPointerCapture = vi.fn()
    HTMLElement.prototype.releasePointerCapture = vi.fn()
    const view = render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    await screen.findByText('Activity 41')
    const card = view.container.querySelector('[data-day-lane="actual"] [data-block-id="41"]')!
    const handle = within(card as HTMLElement).getByRole('button', { name: `Resize block ${edge}` })
    fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientY: EIGHT_AM_PX + 100 })
    fireEvent.pointerMove(window, { pointerId: 1, clientY: EIGHT_AM_PX + Number(y) })
    fireEvent.pointerUp(window, { pointerId: 1, clientY: EIGHT_AM_PX + Number(y) })
    await waitFor(() => expect(activityFake.correct).toHaveBeenCalledWith('edit', 41,
      { start_at: expectedStart, end_at: expectedEnd }, { guard: expect.any(Function) }))
  })

  it('moves the whole Actual through the journal and keeps the new times for a subsequent note', async () => {
    const record = { id: 41, task_type_id: 1, task_type: taskTypes[0], task_id: null, task: null, name: 'Writing',
      note: null, planned_block_id: null, start_at: '2026-05-31T22:00:12.345678Z', end_at: '2026-06-01T01:00:12.345678Z' }
    const snapshot = { records: [record], reporting_timezone: 'UTC', server_at: dayPayload.meta.server_now_iso }
    activityFake.snapshot = snapshot
    HTMLElement.prototype.setPointerCapture = vi.fn()
    HTMLElement.prototype.releasePointerCapture = vi.fn()
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    const body = await screen.findByRole('button', { name: 'Edit actual block' })
    const down = { button: 0, pointerId: 1, clientY: 46 }
    fireEvent.pointerDown(body, down)
    fireEvent.pointerMove(window, { ...down, clientY: 92 })
    fireEvent.pointerUp(window, { ...down, clientY: 92 })
    const moved = { start_at: '2026-05-31T22:30:12.345678Z', end_at: '2026-06-01T01:30:12.345678Z' }
    await waitFor(() => expect(activityFake.correct).toHaveBeenCalledExactlyOnceWith('edit', record.id, moved,
      { guard: expect.any(Function) }))
    const { guard } = (activityFake.correct.mock.calls[0] as unknown[])[3] as { guard: (value: typeof snapshot) => boolean }
    const next = { ...snapshot, records: [{ ...record, ...moved }] }
    expect(guard(snapshot)).toBe(true)
    expect(guard(next)).toBe(false)
    act(() => { activityFake.snapshot = next; activityFake.emit() })
    const editor = within(screen.getByRole('form', { name: 'Edit Actual Block' }))
    expect(editor.getByLabelText('Start date')).toHaveValue('2026-05-31')
    expect(editor.getByLabelText('Start time')).toHaveValue('22:30')
    expect(editor.getByLabelText('End time')).toHaveValue('01:30')
    fireEvent.change(editor.getByLabelText('Note'), { target: { value: 'Keep the whole recording' } })
    fireEvent.click(editor.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(activityFake.correct).toHaveBeenLastCalledWith('edit', record.id,
      { note: 'Keep the whole recording' }, { expectedRecording: next.records[0], guard: expect.any(Function) }))
  })

  it.each(['2026-06-01', '2026-06-02'])('retains no-space feedback for occupied Actual time when today is %s', async (today) => {
    const fallbackFetch = globalThis.fetch
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === '/api/days/2026-06-01'
        ? Promise.resolve(jsonResponse({ ...dayPayload, meta: { ...dayPayload.meta, today }, actual_blocks: [{
          start_minute: 0, end_minute: 1440,
          actual_block: { id: 41, task_type_id: 1, task_type: taskTypes[0], task_id: null, task: null,
            name: 'Recorded activity', note: null, planned_block_id: null,
            start_at: '2026-06-01T00:00:00Z', end_at: '2026-06-02T00:00:00Z', created_at: '', updated_at: '' },
        }] }))
        : fallbackFetch(input, init))
    const view = render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    await screen.findByTestId('day-timeline')
    fireEvent.click(view.container.querySelector('[data-day-lane="actual"]')!, { clientY: EIGHT_AM_PX + 47 })
    expect(screen.getByRole('alert')).toHaveTextContent('No available space in this day')
    expect(screen.queryByTestId('draft-block')).not.toBeInTheDocument()
  })

  it('places a manual Actual draft beside occupied time and fits future clicks into elapsed time', async () => {
    standaloneActual = {
      id: 41, task_type_id: 1, task_type: taskTypes[0], task_id: null, task: null,
      name: 'Recorded activity', note: null, planned_block_id: null,
      start_at: '2026-06-01T08:30:00Z', end_at: '2026-06-01T09:00:00Z', created_at: '', updated_at: '',
    }
    const view = render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    await screen.findByText('Recorded activity')
    const lane = view.container.querySelector('[data-day-lane="actual"]')!
    fireEvent.click(lane, { clientY: EIGHT_AM_PX + 461 }) // 13:00, more than 30 minutes from an elapsed slot
    expect(screen.getByTestId('draft-block').style.top).toBe(`${EIGHT_AM_PX + 322}px`)
    fireEvent.click(lane, { clientY: EIGHT_AM_PX + 47 }) // 08:30, nearest full slot ties and goes later to 09:00
    expect(screen.getByTestId('draft-block').style.top).toBe(`${EIGHT_AM_PX + 92}px`)
  })

  it('places a Ready to Plan task past the last occupied fraction of a minute', async () => {
    const user = userEvent.setup()
    vi.spyOn(api, 'getDay').mockResolvedValue({ ...dayPayload, time_blocks: [{
      ...dayPayload.time_blocks[0]!, start_at: '2026-06-01T08:00:00Z', end_at: '2026-06-01T08:30:00.000001Z',
    }] })
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    await user.click((await screen.findAllByRole('button', { name: /Write launch narrative/ }))[0]!)
    fireEvent.click(screen.getByTestId('planned-placement-target'), { clientY: EIGHT_AM_PX + 47 })
    await waitFor(() => {
      const request = vi.mocked(globalThis.fetch).mock.calls.find(([input, init]) =>
        String(input).includes('/days/2026-06-01/blocks') && init?.method === 'POST')
      expect(JSON.parse(String(request?.[1]?.body))).toMatchObject({ start_minute: 511, end_minute: 541, task_id: 77 })
    })
  })

  it('places a selected task over an occupied card at the closest available time', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    const taskButtons = await screen.findAllByRole('button', { name: /Write launch narrative/ })
    await user.click(taskButtons[0]!)
    // Overlay covers the saved card at 08:00; its ordinary editor must not open.
    fireEvent.click(screen.getByTestId('planned-placement-target'), { clientY: EIGHT_AM_PX + 1 })
    await waitFor(() => {
      const request = vi.mocked(globalThis.fetch).mock.calls.find(([input, init]) =>
        String(input).includes('/days/2026-06-01/blocks') && init?.method === 'POST')
      expect(request).toBeDefined()
      expect(JSON.parse(String(request?.[1]?.body))).toMatchObject({ start_minute: 510, end_minute: 540, task_id: 77 })
    })
  })

  it('places a nested quota Session Task as an ordinary Planned Task', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)

    const sessionTitle = (await screen.findAllByText('Gym · Session 1'))[0]!
    await user.click(sessionTitle.closest('button')!)
    const plannedLane = screen.getByTestId('day-timeline').querySelector('[data-day-lane="planned"]')
    expect(plannedLane).not.toBeNull()
    fireEvent.click(plannedLane!, { clientY: EIGHT_AM_PX + 47 })

    await waitFor(() => {
      const createBlock = vi.mocked(globalThis.fetch).mock.calls.find(([input, init]) =>
        String(input).includes('/days/2026-06-01/blocks') && init?.method === 'POST' &&
        JSON.parse(String(init.body)).task_id === 79,
      )
      expect(createBlock).toBeDefined()
      expect(JSON.parse(String(createBlock?.[1]?.body))).toMatchObject({
        lane: 'planned', task_id: 79,
      })
      expect(JSON.parse(String(createBlock?.[1]?.body))).not.toHaveProperty('task_type_id')
    })
  })

  it('records an Actual from a Planned Block with exact Undo', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/day/2026-06-01']}>
        <Routes>
          <Route path="/day/:date" element={<TodayPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await user.click((await screen.findAllByRole('button', { name: 'Edit planned block' }))[0]!)
    await user.click((await screen.findAllByRole('button', { name: 'Record Actual as planned' }))[0]!)

    await waitFor(() => {
      expect(vi.mocked(globalThis.fetch)).toHaveBeenCalledWith(
        '/api/planned-blocks/10/record-actual-as-planned',
        expect.objectContaining({ method: 'POST' }),
      )
    })
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeInTheDocument()
    await user.click(screen.getAllByRole('button', { name: 'Record Actual as planned' })[0]!)
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(await screen.findByText('Already recorded')).toBeInTheDocument()
    const originalFetch = globalThis.fetch
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === '/api/days/2026-06-02' ? Promise.resolve(jsonResponse({ ...dayPayload, date: '2026-06-02' })) : originalFetch(input, init))
    await user.click(screen.getByRole('button', { name: 'Next day' }))
    await waitFor(() => expect(screen.getByTestId('day-date')).toHaveTextContent('2026-06-02'))
    expect(screen.queryByText('Already recorded')).not.toBeInTheDocument()
  })

  it('clears the repeated recording message when Undo removes that recording', async () => {
    const user = userEvent.setup()
    const originalFetch = globalThis.fetch
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes('/undo-record-actual') ? Promise.resolve(new Response(null, { status: 204 })) : originalFetch(input, init))
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes>
      <Route path="/day/:date" element={<TodayPage />} />
    </Routes></MemoryRouter>)
    await user.click((await screen.findAllByRole('button', { name: 'Edit planned block' }))[0]!)
    const record = (await screen.findAllByRole('button', { name: 'Record Actual as planned' }))[0]!
    await user.click(record)
    await user.click(record)
    expect(recordingCalls).toBe(2)
    await user.click(await screen.findByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument())
    expect(screen.queryByText('Already recorded')).not.toBeInTheDocument()
  })

  it('keeps a newer recording Undo when an older Undo request completes', async () => {
    const user = userEvent.setup()
    const originalFetch = globalThis.fetch
    let finishUndo!: (response: Response) => void
    const undoPending = new Promise<Response>((resolve) => { finishUndo = resolve })
    let records = 0
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/planned-blocks/10/undo-record-actual')) return undoPending
      if (url.includes('/planned-blocks/10/record-actual-as-planned')) {
        records++
        return Promise.resolve(jsonResponse({ status: 'recorded', actual_block: { id: 12 }, undo_token: `token-${records}` }, 201))
      }
      return originalFetch(input, init)
    })
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes>
      <Route path="/day/:date" element={<TodayPage />} />
    </Routes></MemoryRouter>)
    await user.click((await screen.findAllByRole('button', { name: 'Edit planned block' }))[0]!)
    await user.click(screen.getAllByRole('button', { name: 'Record Actual as planned' })[0]!)
    await user.click(await screen.findByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/planned-blocks/10/undo-record-actual'),
      expect.objectContaining({ body: JSON.stringify({ undo_token: 'token-1' }) }),
    ))
    await user.click((await screen.findAllByRole('button', { name: 'Edit planned block' }))[0]!)
    await user.click((await screen.findAllByRole('button', { name: 'Record Actual as planned' }))[0]!)
    await waitFor(() => expect(records).toBe(2))
    finishUndo(new Response(null, { status: 204 }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/planned-blocks/10/undo-record-actual'),
      expect.objectContaining({ body: JSON.stringify({ undo_token: 'token-2' }) }),
    ))
  })

  it('delegates untyped Ready to Plan fallback resolution to the backend', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/day/2026-06-01']}>
        <Routes>
          <Route path="/day/:date" element={<TodayPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const taskTitles = await screen.findAllByText('Plan untyped report')
    const taskButton = taskTitles[0]!.closest('button')
    expect(taskButton).not.toBeNull()
    expect(screen.getAllByRole('button', { name: 'Drag Plan untyped report to Planned timeline' })).not.toHaveLength(0)
    await user.click(taskButton!)

    const plannedLane = screen.getByTestId('day-timeline').querySelector('[data-day-lane="planned"]')
    expect(plannedLane).not.toBeNull()
    fireEvent.click(plannedLane!, { clientY: EIGHT_AM_PX + 47 })

    await waitFor(() => {
      const calls = vi.mocked(globalThis.fetch).mock.calls
      const createType = calls.find(([input, init]) =>
        String(input).endsWith('/task-types') && init?.method === 'POST',
      )
      const createBlock = calls.find(([input, init]) =>
        String(input).includes('/days/2026-06-01/blocks') && init?.method === 'POST',
      )
      expect(createType).toBeUndefined()
      expect(createBlock).toBeDefined()
      expect(JSON.parse(String(createBlock?.[1]?.body))).toMatchObject({
        lane: 'planned',
        task_id: 78,
        start_minute: 510,
        end_minute: 540,
      })
      expect(JSON.parse(String(createBlock?.[1]?.body))).not.toHaveProperty('task_type_id')
    })
  })

  it('keeps the Planned Block inspector focused on planning', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/day/2026-06-01']}><Routes><Route path="/day/:date" element={<TodayPage />} /></Routes></MemoryRouter>)
    await user.click((await screen.findAllByRole('button', { name: 'Edit planned block' }))[0]!)
    expect(screen.getAllByRole('button', { name: 'Record Actual as planned' })[0]).toBeVisible()
  })

  it.each([
    { state: 'selected task and its unsubmitted draft', clearSelectionFirst: false },
    { state: 'task-linked draft after its selection is cleared', clearSelectionFirst: true },
  ])('discards a $state when readiness removal becomes pending', async ({ clearSelectionFirst }) => {
    // An untyped Task keeps the draft open until Create block.
    let releaseSave!: () => void
    readySaveGate = new Promise<void>((resolve) => { releaseSave = resolve })
    const coordinator = new ReadinessCoordinator()
    render(
      <MemoryRouter initialEntries={['/day/2026-06-01']}>
        <ReadinessProvider coordinator={coordinator}>
          <Routes>
            <Route path="/day/:date" element={<TodayPage />} />
          </Routes>
        </ReadinessProvider>
      </MemoryRouter>,
    )

    await screen.findAllByRole('button', { name: 'Plan untyped report' })
    const plannedLane = screen.getByTestId('day-timeline').querySelector('[data-day-lane="planned"]')
    expect(plannedLane).not.toBeNull()
    fireEvent.click(plannedLane!, { clientY: EIGHT_AM_PX + 47 })
    expect(await screen.findByRole('heading', { name: 'New block' })).toBeInTheDocument()

    const readyQueue = screen.getByRole('region', { name: 'Ready to Plan tasks' })
    const readyChoice = within(readyQueue).getByRole('button', { name: 'Plan untyped report' })
    fireEvent.click(readyChoice)
    expect(screen.getByRole('button', { name: 'Plan untyped report' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('heading', { name: 'New block' })).toBeInTheDocument()
    expect(screen.getByText('Selected from Ready to Plan')).toBeInTheDocument()
    expect(screen.getByText(/is selected\. Choose a time/)).toHaveTextContent('Plan untyped report')
    if (clearSelectionFirst) {
      fireEvent.click(screen.getByRole('button', { name: 'Plan untyped report' }))
      expect(screen.getByRole('button', { name: 'Plan untyped report' })).toHaveAttribute('aria-pressed', 'false')
      expect(screen.queryByText(/is selected\. Choose a time/)).not.toBeInTheDocument()
      expect(screen.getByText('Selected from Ready to Plan')).toBeInTheDocument()
    }

    const task = {
      id: 78,
      title: 'Plan untyped report',
      ready_to_plan: true,
      task_type_id: null,
      task_type: taskTypes[0],
      status: 'open',
      subtasks: [],
    }
    let removal!: Promise<void>
    await act(async () => {
      removal = coordinator.setReadyToPlan(task, false)
      await Promise.resolve()
    })

    await waitFor(() => {
      expect(screen.queryByText(/is selected\. Choose a time/)).not.toBeInTheDocument()
      expect(screen.queryByRole('heading', { name: 'New block' })).not.toBeInTheDocument()
      expect(screen.queryByText('Selected from Ready to Plan')).not.toBeInTheDocument()
    })

    await act(async () => {
      releaseSave()
      await removal
    })
  })

  it('clears the draft after creating a standalone Actual so no stale discard prompt follows', async () => {
    const user = userEvent.setup()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false)
    render(
      <MemoryRouter initialEntries={['/day/2026-06-01']}>
        <Routes>
          <Route path="/day/:date" element={<TodayPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const rail = await screen.findByRole('complementary', { name: 'Block details' })
    const actualLane = screen.getByTestId('day-timeline').querySelector('[data-day-lane="actual"]')
    expect(actualLane).not.toBeNull()
    fireEvent.click(actualLane!, { clientY: EIGHT_AM_PX + 47 })

    await user.type(within(rail).getByLabelText('Block Name (optional)'), 'Evening walk')
    await user.click(within(rail).getByRole('button', { name: 'Create block' }))

    await waitFor(() => expect(activityFake.correct).toHaveBeenCalledWith(
      'add', null, expect.objectContaining({ name: 'Evening walk' }),
    ))

    // The draft is gone and nothing is dirty, so selecting a block does not prompt.
    await user.click((await screen.findAllByRole('button', { name: 'Edit planned block' }))[0]!)
    expect(confirmSpy).not.toHaveBeenCalled()
  })

  it('asks before discarding unsaved note when selecting another block', async () => {
    const user = userEvent.setup()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false)

    render(
      <MemoryRouter initialEntries={['/day/2026-06-01']}>
        <Routes>
          <Route path="/day/:date" element={<TodayPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByRole('complementary', { name: 'Block details' })
    await user.click(screen.getAllByRole('button', { name: /Edit planned block/i })[0]!)
    await screen.findByLabelText('Task type', { exact: true })

    const note = screen.getByLabelText('Note')
    await user.clear(note)
    await user.type(note, 'draft note')

    await user.click(screen.getAllByRole('button', { name: /Edit planned block/i })[1]!)

    expect(confirmSpy).toHaveBeenCalled()
    expect(screen.getByLabelText('Task type', { exact: true })).toHaveValue('alpha')

    confirmSpy.mockRestore()
  })

  it('deselects the block when clicking outside the timeline', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/day/2026-06-01']}>
        <Routes>
          <Route path="/day/:date" element={<TodayPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const rail = await screen.findByRole('complementary', { name: 'Block details' })
    await user.click(screen.getAllByRole('button', { name: /Edit planned block/i })[0]!)
    await screen.findByLabelText('Task type', { exact: true })
    expect(within(rail).getByLabelText('Task type', { exact: true })).toBeInTheDocument()

    await user.click(screen.getByTestId('day-nav'))

    await waitFor(() => {
      expect(within(rail).queryByLabelText('Task type', { exact: true })).not.toBeInTheDocument()
    })
  })

  it('does not deselect on outside click when user cancels discard', async () => {
    const user = userEvent.setup()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false)

    render(
      <MemoryRouter initialEntries={['/day/2026-06-01']}>
        <Routes>
          <Route path="/day/:date" element={<TodayPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByRole('complementary', { name: 'Block details' })
    await user.click(screen.getAllByRole('button', { name: /Edit planned block/i })[0]!)
    await screen.findByLabelText('Task type', { exact: true })

    const note = screen.getByLabelText('Note')
    await user.clear(note)
    await user.type(note, 'draft note')

    await user.click(screen.getByTestId('day-nav'))

    expect(confirmSpy).toHaveBeenCalled()
    expect(screen.getByLabelText('Task type', { exact: true })).toHaveValue('alpha')

    confirmSpy.mockRestore()
  })

  it('re-scrolls to the Now Line when Today is requested while already viewing Today', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-06-01T12:00:00Z'))
    const user = userEvent.setup()
    const scrollBy = vi.spyOn(window, 'scrollBy').mockImplementation(() => undefined)
    try {
      render(
        <MemoryRouter initialEntries={['/day/2026-06-01']}>
          <Routes>
            <Route path="/day/:date" element={<TodayPage />} />
          </Routes>
        </MemoryRouter>,
      )
      await screen.findByTestId('day-timeline')
      expect(scrollBy).toHaveBeenCalled()
      const afterLoad = scrollBy.mock.calls.length
      await user.click(within(screen.getByTestId('day-nav')).getByRole('button', { name: 'Today' }))
      expect(scrollBy.mock.calls.length).toBeGreaterThan(afterLoad)
    } finally {
      vi.useRealTimers()
    }
  })

  it('scrolls a Block deep link instead of the Now Line', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-06-01T12:00:00Z'))
    const originalScrollIntoView = HTMLElement.prototype.scrollIntoView
    const scrollIntoView = vi.fn()
    HTMLElement.prototype.scrollIntoView = scrollIntoView
    try {
      render(
        <MemoryRouter initialEntries={['/day/2026-06-01?block=10']}>
          <Routes>
            <Route path="/day/:date" element={<TodayPage />} />
          </Routes>
        </MemoryRouter>,
      )
      await screen.findByTestId('day-timeline')
      expect(screen.getByTestId('day-timeline').closest('[data-auto-scroll-to-now]')).toHaveAttribute('data-auto-scroll-to-now', 'false')
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalled())
    } finally {
      HTMLElement.prototype.scrollIntoView = originalScrollIntoView
      vi.useRealTimers()
    }
  })
})
