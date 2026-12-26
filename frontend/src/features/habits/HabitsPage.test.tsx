import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { HabitsPage } from './HabitsPage'
import type { Habit, HabitDay, HabitsWeek } from './habitsApi'

const priorMonday = '2026-11-30'
const monday = '2026-12-07'
const today = '2026-12-12'
const missed: HabitDay = { date: priorMonday, state: 'missed', count: 0, target: null, tickable: true }

const routine: Habit = {
  template_id: 31,
  title: 'Morning routine',
  mode: 'scheduled',
  status: 'active',
  frequency: 'weekly',
  interval: 1,
  weekdays: [0],
  month_day: null,
  quota_count: null,
  days: [missed],
  total: { done: 0, target: 1, unit: 'days', month: null, tone: 'missed' },
  tracked: true,
  items: [],
}

function week(weekStart: string, habits: Habit[]): HabitsWeek {
  return { week_start: weekStart, today, earliest_week_start: priorMonday, habits }
}

function mockApi(handler: (pathname: string, method: string, body: unknown) => unknown) {
  return vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const data = url.pathname.endsWith('/health')
      ? { today, timezone: 'UTC' }
      : handler(url.pathname.slice(url.pathname.indexOf('/api') + 4) + url.search, init?.method ?? 'GET', init?.body ? JSON.parse(String(init.body)) : null)
    return data instanceof Response ? data : Response.json(data)
  }))
}

function showPage() {
  render(<MemoryRouter initialEntries={['/habits']}><HabitsPage /></MemoryRouter>)
  return userEvent.setup()
}

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('HabitsPage', () => {
  it('navigates bounded history and records or removes a dated completion', async () => {
    let done = false
    const history = () => week(priorMonday, [{
      ...routine,
      status: 'paused',
      days: [{ ...missed, state: done ? 'met' : 'missed' }],
      total: { ...routine.total, done: done ? 1 : 0, tone: done ? 'met' : 'missed' },
    }])
    const writes: string[] = []
    mockApi((path, method) => {
      if (path === '/habits') return week(monday, [])
      if (path === `/habits?week=${priorMonday}`) return history()
      if (path === '/habits/31/days/2026-11-30') {
        writes.push(method)
        done = method === 'POST'
        return history()
      }
      throw new Error(`Unexpected ${method} ${path}`)
    })

    const user = showPage()
    expect(await screen.findByRole('button', { name: 'Next week' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Previous week' }))
    expect(await screen.findByRole('link', { name: 'Morning routine' })).toHaveAttribute('href', '/battle-plan?view=recurring&recurring=31&status=paused')
    expect(screen.getByRole('button', { name: 'Previous week' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: /Morning routine.*November 30.*Missed/ }))
    expect(await screen.findByText('1/1')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Morning routine.*November 30.*Met/ }))
    expect(await screen.findByText('0/1')).toBeInTheDocument()
    expect(writes).toEqual(['POST', 'DELETE'])
    await user.click(screen.getByRole('button', { name: 'This week' }))
    expect(await screen.findByText(/No habits this week/)).toBeInTheDocument()
  })

  it('changes a checklist item without exposing the untracked series as a habit', async () => {
    let checked = false
    const weeks = () => week(monday, [{
      ...routine,
      tracked: false,
      items: [{
        item_id: 81,
        title: 'Stretch',
        days: [
          { ...missed, date: monday, state: checked ? 'met' : 'missed' },
          { ...missed, date: '2026-12-08', state: 'not_due', tickable: false },
        ],
        total: { ...routine.total, done: checked ? 1 : 0, tone: checked ? 'met' : 'open' },
      }],
    }])
    mockApi((path, method) => {
      if (path === '/habits') return weeks()
      if (path === '/habits/31/items/81/days/2026-12-07' && method === 'POST') {
        checked = true
        return weeks()
      }
      throw new Error(`Unexpected ${method} ${path}`)
    })

    const user = showPage()
    const item = await screen.findByRole('row', { name: /Stretch/ })
    expect(within(screen.getByRole('row', { name: /Morning routine.*1 item/ })).queryByRole('button', { name: /Missed/ })).not.toBeInTheDocument()
    expect(within(item).getByText('Not due')).toBeInTheDocument()
    expect(within(item).getAllByRole('button')).toHaveLength(1)
    await user.click(within(item).getByRole('button', { name: /Stretch.*Missed/ }))
    expect(await within(item).findByRole('button', { name: /Stretch.*Met/ })).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: '1 item' }))
    expect(screen.queryByRole('row', { name: /Stretch/ })).not.toBeInTheDocument()
    cleanup()
    const resumed = showPage()
    const disclosure = await screen.findByRole('button', { name: '1 item' })
    expect(disclosure).toHaveAttribute('aria-expanded', 'false')
    await resumed.click(disclosure)
    expect(await screen.findByRole('button', { name: /Stretch.*Met/ })).toHaveAttribute('aria-pressed', 'true')
  })

  it('shows checklist progress and counts fully done groups once even when collapsed', async () => {
    const completed = { ...missed, date: monday, state: 'met' } satisfies HabitDay
    const tuesday = '2026-12-08'
    mockApi(() => week(monday, [{
      ...routine,
      tracked: false,
      items: [
        { item_id: 80, title: 'Stretch', days: [completed, { ...completed, date: tuesday }], total: routine.total },
        { item_id: 81, title: 'Walk', days: [{ ...missed, date: monday }, { ...completed, date: tuesday }], total: routine.total },
        { item_id: 82, title: 'Cycle', days: [{ ...missed, date: monday, state: 'excused', tickable: false }], total: routine.total },
      ],
    }]))

    const user = showPage()
    const group = await screen.findByRole('row', { name: /Morning routine.*3 items/ })
    expect(within(group).getByText('1 of 2 checklist items done')).toBeInTheDocument()
    expect(within(group).getByText('2 of 2 checklist items done')).toBeInTheDocument()
    const footer = screen.getByRole('row', { name: /Done per day/ })
    expect(within(footer).getAllByRole('cell').slice(0, 2).map(cell => cell.textContent)).toEqual(['0', '1'])

    await user.click(within(group).getByRole('button', { name: '3 items' }))
    expect(screen.queryByRole('row', { name: /Stretch/ })).not.toBeInTheDocument()
    expect(within(group).getByText('1 of 2 checklist items done')).toBeInTheDocument()
    expect(within(footer).getAllByRole('cell')[1]).toHaveTextContent('1')
  })

  it('adds quota sessions beyond target and preserves the confirmed count after a failed write', async () => {
    let count = 3
    let rejected = false
    const quotaWeek = () => week(monday, [{
      ...routine,
      title: 'Read',
      mode: 'quota',
      quota_count: 3,
      days: [{ date: monday, state: 'count', count, target: null, tickable: true }],
      total: { done: count, target: 3, unit: 'sessions', month: null, tone: count >= 3 ? 'met' : 'open' },
    }])
    mockApi((path, method) => {
      if (path === '/habits') return quotaWeek()
      if (path === '/habits/31/days/2026-12-07') {
        if (method === 'DELETE' && !rejected) {
          rejected = true
          return Response.json({ detail: 'Could not remove the session' }, { status: 422 })
        }
        count += method === 'POST' ? 1 : -1
        return quotaWeek()
      }
      throw new Error(`Unexpected ${method} ${path}`)
    })

    const user = showPage()
    await user.click(await screen.findByRole('button', { name: /Read.*3 sessions/ }))
    const dialog = within(screen.getByRole('dialog', { name: 'Read' }))
    await user.click(dialog.getByRole('button', { name: 'Add one session' }))
    expect(await screen.findByText('4/3')).toBeInTheDocument()
    await user.click(dialog.getByRole('button', { name: 'Remove one session' }))
    expect(await dialog.findByRole('alert')).toHaveTextContent('Could not remove the session')
    expect(dialog.getByText('4')).toBeInTheDocument()
    await user.click(dialog.getByRole('button', { name: 'Remove one session' }))
    await waitFor(() => expect(dialog.queryByRole('alert')).not.toBeInTheDocument())
    expect(await screen.findByText('3/3')).toBeInTheDocument()
  })

  it('creates a tracked quota directly and stops tracking without replacing task fields', async () => {
    const writes: unknown[] = []
    const template = {
      id: 31, title: 'Run', mode: 'quota', frequency: 'weekly', quota_count: 3, interval: 1,
      start_date: today, checklist_items: [], track_as_habit: true, description: 'Keep this',
    }
    mockApi((path, method, body) => {
      if (path === '/habits') return week(monday, writes.length === 1 ? [{ ...routine, title: 'Run' }] : [])
      if (path === '/recurring-templates/preview') return { past_cycles: 0, past_tasks: 0 }
      if (path === '/recurring-templates' || path === '/recurring-templates/31') {
        if (method !== 'GET') writes.push(body)
        return template
      }
      throw new Error(`Unexpected ${method} ${path}`)
    })
    const user = showPage()
    await user.click(await screen.findByRole('button', { name: 'Add habit' }))
    await user.type(screen.getByLabelText('Habit name'), 'Run')
    await user.click(screen.getByRole('radio', { name: 'Times per period' }))
    await user.click(screen.getByRole('button', { name: 'Create habit' }))
    await user.click(await screen.findByRole('button', { name: 'Edit Run' }))
    await user.click(await screen.findByRole('checkbox', { name: /Track as habit/ }))
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText(/No habits this week/)
    expect(writes).toHaveLength(2)
    expect(writes[0]).toMatchObject({ title: 'Run', track_as_habit: true, mode: 'quota', frequency: 'weekly', quota_count: 3, start_date: today })
    expect(writes[1]).toEqual({ track_as_habit: false })
    expect(writes[1]).not.toHaveProperty('description')
    expect(writes[1]).not.toHaveProperty('checklist_titles')
  })

  it.each(['name', 'repeat', 'planned'])('only saves the intended Habit change for %s', async action => {
    const writes: unknown[] = []
    const template = {
      id: 31, title: routine.title, mode: 'scheduled', frequency: 'daily', weekdays: [], interval: 1,
      start_date: today, checklist_items: [], track_as_habit: true,
      preplanning_schedule: action === 'planned'
        ? { slots: [{ key: 'slot', weekday: null, start_minute: 600, end_minute: 645 }] } : null,
    }
    mockApi((path, method, body) => {
      if (path === '/habits') return week(monday, [routine])
      if (path === '/recurring-templates/preview') return { past_cycles: 0, past_tasks: 0 }
      if (path === '/recurring-templates/31') {
        if (method === 'PATCH') writes.push(body)
        return template
      }
      throw new Error(`Unexpected ${method} ${path}`)
    })
    const user = showPage()
    await user.click(await screen.findByRole('button', { name: 'Edit Morning routine' }))
    const name = await screen.findByLabelText('Habit name')
    if (action === 'name') await user.type(name, ' revised')
    else await user.click(screen.getByRole('button', { name: 'Weekdays' }))
    const save = screen.getByRole('button', { name: 'Save changes' })
    if (action === 'planned') {
      expect(save).toBeDisabled()
      expect(screen.getByRole('alert')).toHaveTextContent(/Edit series/)
      await user.click(screen.getByRole('button', { name: 'Daily' }))
      expect(save).toBeEnabled()
      expect(writes).toEqual([])
      return
    }
    await user.click(save)
    await waitFor(() => expect(writes).toEqual([action === 'name'
      ? { title: 'Morning routine revised' }
      : { frequency: 'weekly', weekdays: [0, 1, 2, 3, 4] }]))
  })

  it('opts in a single checklist item while keeping existing tracked items', async () => {
    const selected: unknown[] = []
    mockApi((path, method, body) => {
      if (path === '/habits') return week(monday, [])
      if (path === '/recurring-templates?status=active') return [{
        id: 31,
        title: 'Morning routine',
        mode: 'scheduled',
        track_as_habit: false,
        checklist_items: [
          { id: 77, title: 'Coffee', track_as_habit: true },
          { id: 81, title: 'Stretch', track_as_habit: false },
        ],
      }, {
        id: 32, title: 'Swim', mode: 'quota', track_as_habit: true,
        checklist_items: [{ id: 82, title: 'Legacy item', track_as_habit: false }],
      }]
      if (path === '/recurring-templates/31' && method === 'PATCH') {
        selected.push(body)
        return {}
      }
      throw new Error(`Unexpected ${method} ${path}`)
    })

    const user = showPage()
    await user.click(await screen.findByRole('button', { name: 'Track an existing task or checklist item' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Add habit' }))
    expect(await dialog.findByRole('button', { name: 'Track Morning routine as a habit' })).toBeInTheDocument()
    expect(dialog.queryByText('Swim')).not.toBeInTheDocument()
    expect(dialog.queryByText('Legacy item')).not.toBeInTheDocument()
    expect(dialog.queryByRole('button', { name: /Track Coffee/ })).not.toBeInTheDocument()
    await user.click(dialog.getByRole('button', { name: 'Track Stretch from Morning routine as a habit' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Add habit' })).not.toBeInTheDocument())
    expect(selected).toEqual([{ track_checklist_item_id: 81 }])
  })
})
