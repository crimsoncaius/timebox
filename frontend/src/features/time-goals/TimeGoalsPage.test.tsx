import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { TimeGoal, TimeGoalsWeek } from '../../lib/api'
import { TimeGoalsPage } from './TimeGoalsPage'

const today = '2026-12-10'
const monday = '2026-12-07'
const previousWeek = '2026-11-30'

const goal: TimeGoal = {
  id: 5,
  task_type_id: 11,
  task_type: 'learning',
  unit: 'day',
  interval: 1,
  target_minutes: 120,
  start_date: previousWeek,
  end_date: null,
  next_target_minutes: null,
  next_target_date: '2026-12-11',
  period: {
    start: today, end: today, target_minutes: 120, duration_seconds: 2700, outcome: 'in_progress',
    blocks: [{
      id: 6, name: 'Read the chapter', task_type: 'learning/reading',
      start_at: '2026-12-09T15:45:00Z', end_at: '2026-12-09T16:45:00Z', credited_seconds: 2700,
    }],
  },
  days: { [today]: 2700, '2026-12-09': 900 },
}

function setup(respond: (url: URL, init?: RequestInit) => Response | Promise<Response> | undefined) {
  const fetch = vi.fn((input: string, init?: RequestInit) => {
    const url = new URL(input, 'http://timebox.test')
    const res = respond(url, init)
    if (res) return Promise.resolve(res)
    if (url.pathname.endsWith('/health')) return Promise.resolve(Response.json({ today, timezone: 'Asia/Singapore' }))
    if (url.pathname.endsWith('/task-types')) return Promise.resolve(Response.json([
      { id: 11, name: 'learning', created_at: '', updated_at: '' },
      { id: 12, name: 'learning/reading', created_at: '', updated_at: '' },
    ]))
    return Promise.resolve(Response.json({ detail: 'Unexpected request' }, { status: 404 }))
  })
  vi.stubGlobal('fetch', fetch)
  render(<MemoryRouter initialEntries={['/time-goals']}><TimeGoalsPage /></MemoryRouter>)
  return userEvent.setup()
}

function week(goals: TimeGoal[], date = monday) {
  return Response.json({
    today, week_start: date, earliest_week_start: previousWeek,
    timezone: 'Asia/Singapore', captured_at: '2026-12-10T12:00:00Z', goals,
  } satisfies TimeGoalsWeek)
}

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open') }
})
afterEach(() => vi.unstubAllGlobals())

it('keeps the current week interactive during a scheduled refresh', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  try {
    let finish!: (response: Response) => void
    const refresh = new Promise<Response>(resolve => { finish = resolve })
    let reads = 0
    setup(url => {
      if (!url.pathname.endsWith('/time-goals')) return
      if (url.searchParams.has('week')) return week([], previousWeek)
      return ++reads === 1 ? week([goal]) : refresh
    })
    await screen.findByText('45m / 2h')
    act(() => vi.advanceTimersByTime(60_000))
    expect(reads).toBe(2)
    expect(screen.queryByText('Loading Time Goals…')).not.toBeInTheDocument()
    expect(screen.getByText('45m / 2h')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Previous week' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: 'Previous week' }))
    expect(await screen.findByText('No Time Goals for this week')).toBeInTheDocument()
    await act(async () => finish(week([goal])))
    expect(screen.getByRole('button', { name: 'Previous week' })).toBeDisabled()
    expect(screen.queryByText('45m / 2h')).not.toBeInTheDocument()
  } finally {
    vi.useRealTimers()
  }
})

it('reads a selected day’s period and preserves the reporting week across a failed request and retry', async () => {
  let periodReads = 0
  const user = setup(url => {
    if (url.pathname.endsWith('/5/period')) {
      expect(url.searchParams.get('anchor')).toBe('2026-12-09')
      expect(url.searchParams.get('week')).toBe(monday)
      if (++periodReads === 1) return Response.json({ detail: 'Period unavailable' }, { status: 503 })
      return Response.json({
        ...goal, period: {
          ...goal.period, start: '2026-12-09', end: '2026-12-09',
          target_minutes: 60, duration_seconds: 900, outcome: 'missed', blocks: [],
        },
      } satisfies TimeGoal)
    }
    if (url.pathname.endsWith('/time-goals')) return url.searchParams.has('week') ? week([], previousWeek) : week([goal])
  })
  expect(await screen.findByText('45m / 2h')).toBeInTheDocument()
  expect(screen.getByText('1h 15m to go')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Next week' })).toBeDisabled()

  const blocks = screen.getByRole('region', { name: 'Actual Blocks' })
  expect(within(blocks).getByText('Read the chapter')).toBeInTheDocument()
  expect(within(blocks).getByText('learning/reading')).toBeInTheDocument()
  expect(within(blocks).getByText('45m')).toBeInTheDocument()
  const dates = screen.getByRole('group', { name: 'Periods for learning' })
  expect(within(dates).getByRole('button', { name: /Dec 11/ })).toBeDisabled()
  await user.click(within(dates).getByRole('button', { name: /15m/ }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Period unavailable')
  await user.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('15m / 1h')).toBeInTheDocument()
  expect(within(dates).getByRole('button', { name: /15m/ })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByText('Missed')).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Previous week' }))
  expect(await screen.findByText('No Time Goals for this week')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Previous week' })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: 'Next week' }))
  expect(await screen.findByText('45m / 2h')).toBeInTheDocument()
})

it('creates a custom cadence with the full target in a shortened first period', async () => {
  let created: TimeGoal | null = null
  const user = setup((url, init) => {
    if (!url.pathname.endsWith('/time-goals')) return
    if (init?.method === 'POST') {
      const body = JSON.parse(String(init.body))
      expect(body).toEqual({ task_type_id: 12, unit: 'month', interval: 2, target_minutes: 120, start_date: '2026-11-18' })
      created = {
        ...goal, ...body, task_type: 'learning/reading',
        period: {
          start: '2026-11-18', end: '2026-12-31', target_minutes: 120,
          duration_seconds: 0, outcome: 'in_progress', blocks: [],
        },
        days: {},
      }
      return Response.json(created, { status: 201 })
    }
    return week(created ? [created] : [])
  })

  await user.click(await screen.findByRole('button', { name: 'Add Time Goal' }))
  const dialog = screen.getByRole('dialog', { name: 'New Time Goal' })
  const type = await within(dialog).findByRole('combobox', { name: 'Task Type' })
  await user.click(type)
  await user.click(within(dialog).getByRole('option', { name: /learning.*reading/i }))
  await user.click(within(dialog).getByRole('button', { name: '2h' }))
  await user.selectOptions(within(dialog).getByLabelText('Period unit'), 'month')
  expect(within(dialog).getByLabelText('Start date')).toHaveValue('2026-12-01')
  await user.clear(within(dialog).getByLabelText('Repeat every'))
  await user.type(within(dialog).getByLabelText('Repeat every'), '2')
  fireEvent.change(within(dialog).getByLabelText('Start date'), { target: { value: '2026-11-18' } })
  await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
  expect(screen.getByRole('dialog', { name: 'Discard changes?' })).toBe(dialog)
  await user.click(within(dialog).getByRole('button', { name: 'Keep editing' }))
  expect(within(dialog).getByText('This first period is shorter. The full target applies.')).toBeInTheDocument()
  expect(within(dialog).getByText('2h by Dec 31, 2026')).toBeInTheDocument()
  await user.click(within(dialog).getByRole('button', { name: 'Create Time Goal' }))
  expect(await screen.findByRole('heading', { name: 'learning/reading' })).toBeInTheDocument()
  expect(screen.getByText('0m / 2h')).toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

it('schedules a target without rewriting history, replaces the cadence, and can delete the ended goal from a past week', async () => {
  let current = goal
  let ended: TimeGoal | null = null
  let targetAttempts = 0
  let deletes = 0
  const user = setup((url, init) => {
    if (url.pathname.endsWith('/5/target') && init?.method === 'PATCH') {
      expect(JSON.parse(String(init.body))).toEqual({ target_minutes: 180 })
      if (++targetAttempts === 1) return Response.json({ detail: 'Try saving again' }, { status: 503 })
      current = { ...goal, next_target_minutes: 180 }
      return new Response(null, { status: 204 })
    }
    if (url.pathname.endsWith('/5/replace') && init?.method === 'POST') {
      expect(JSON.parse(String(init.body))).toEqual({ task_type_id: 11, unit: 'week', interval: 1, target_minutes: 180 })
      ended = { ...goal, end_date: today, period: { ...goal.period, start: previousWeek, end: previousWeek, outcome: 'missed' } }
      current = { ...current, id: 8, unit: 'week', target_minutes: 180, start_date: today, next_target_minutes: null }
      return Response.json(current)
    }
    if (url.pathname.endsWith('/time-goals/5') && init?.method === 'DELETE') {
      ++deletes
      ended = null
      return new Response(null, { status: 204 })
    }
    if (url.pathname.endsWith('/time-goals')) {
      return url.searchParams.get('week') === previousWeek ? week(ended ? [ended] : [], previousWeek) : week([current])
    }
  })

  await user.click(await screen.findByRole('button', { name: 'Edit goal' }))
  const editor = screen.getByRole('dialog', { name: 'Edit Time Goal' })
  const hours = within(editor).getByLabelText('Target hours')
  expect(within(editor).getByText(/Takes effect Dec 11/)).toBeInTheDocument()
  await user.clear(hours)
  await user.type(hours, '3')
  await user.click(within(editor).getByRole('button', { name: 'Save target' }))
  expect(await within(editor).findByRole('alert')).toHaveTextContent('Try saving again')
  expect(hours).toHaveValue(3)
  await user.click(within(editor).getByRole('button', { name: 'Save target' }))
  expect(await screen.findByText('Target changes to 3h on Dec 11, 2026.')).toBeInTheDocument()
  expect(screen.getByText('45m / 2h')).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Edit goal' }))
  const nextEditor = screen.getByRole('dialog', { name: 'Edit Time Goal' })
  expect(within(nextEditor).getByLabelText('Target hours')).toHaveValue(3)
  await user.selectOptions(within(nextEditor).getByLabelText('Period unit'), 'week')
  expect(within(nextEditor).getByText(/An unmet final period is excused/)).toBeInTheDocument()
  await user.click(within(nextEditor).getByRole('button', { name: 'Replace goal' }))
  expect(await screen.findByText(/Every week/)).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Previous week' }))
  expect(await screen.findByText(/Ended Dec 10/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Edit goal' })).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Delete goal' }))
  const confirmation = screen.getByRole('dialog', { name: 'Delete this goal?' })
  expect(confirmation).toHaveTextContent('Recorded time stays in your Actual Blocks.')
  await user.click(within(confirmation).getByRole('button', { name: 'Cancel' }))
  expect(deletes).toBe(0)
  await user.click(screen.getByRole('button', { name: 'Delete goal' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete goal' }))
  await waitFor(() => expect(deletes).toBe(1))
  expect(await screen.findByText('No Time Goals for this week')).toBeInTheDocument()
})

it('shows one selected goal and calculates current pace in the reporting timezone', async () => {
  const user = setup(url => url.pathname.endsWith('/time-goals') ? week([
    goal,
    { ...goal, id: 8, task_type: 'exercise', period: { ...goal.period, duration_seconds: 0, blocks: [] }, days: {} },
  ]) : undefined)

  const learning = await screen.findByRole('button', { name: 'learning' })
  const exercise = screen.getByRole('button', { name: 'exercise' })
  expect(learning).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByText('55m behind pace')).toBeInTheDocument()
  expect(screen.getByRole('progressbar', { name: 'learning progress' })).toHaveAttribute('aria-valuetext', expect.stringContaining('Expected pace 83%'))
  expect(screen.getByText('Read the chapter')).toBeInTheDocument()

  await user.click(exercise)
  expect(learning).toHaveAttribute('aria-pressed', 'false')
  expect(exercise).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('heading', { name: 'exercise' })).toBeInTheDocument()
  expect(screen.queryByText('Read the chapter')).not.toBeInTheDocument()
  expect(screen.getAllByRole('region', { name: 'Actual Blocks' })).toHaveLength(1)
})
