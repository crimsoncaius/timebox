import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { RecurringTemplate } from '../../lib/api'
import { RecurringPage } from './RecurringPage'

function response(data: unknown, status = 200) {
  return status === 204
    ? new Response(null, { status })
    : new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise
  })
  return { promise, resolve }
}

const template: RecurringTemplate = {
  id: 9,
  title: 'Gym',
  description: 'Strength sessions',
  task_type_id: null,
  task_type: null,
  mode: 'quota',
  status: 'active',
  frequency: 'weekly',
  interval: 1,
  weekdays: [],
  month_day: null,
  quota_count: 3,
  start_date: '2099-08-17',
  end_date: null,
  cycle_limit: null,
  urgency: null,
  importance: null,
  paused_at: null,
  ended_at: null,
  created_at: '2099-08-01T00:00:00Z',
  updated_at: '2099-08-01T00:00:00Z',
  checklist_items: [],
  upcoming: [{ key: 'quota:2099-08-17', start: '2099-08-17', end: '2099-08-23' }],
  current_tasks: [{ id: 17, title: 'Gym', deadline_date: '2099-08-23', overdue: false }],
  cadence: '3 times per week',
  next_occurrence: '2099-08-17',
}

describe('RecurringPage', () => {
  const originalFetch = globalThis.fetch
  const originalConfirm = window.confirm
  let active: RecurringTemplate[]
  let paused: RecurringTemplate[]
  let applicationToday: string
  let pastCycles: number

  beforeEach(() => {
    localStorage.clear()
    active = [template]
    paused = []
    applicationToday = '2099-08-16'
    pastCycles = 0
    window.confirm = vi.fn(() => true)
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) return response({ status: 'ok', today: applicationToday, timezone: 'UTC' })
      if (url.endsWith('/projects')) return response([])
      if (url.endsWith('/task-types')) return response([])
      if (url.includes('/recurring-templates?status=active')) return response(active)
      if (url.includes('/recurring-templates?status=paused')) return response(paused)
      if (url.includes('/recurring-templates?status=ended')) return response([])
      if (url.endsWith('/recurring-templates/preview')) {
        return response({
          upcoming: [{ key: 'scheduled:2099-08-17', start: '2099-08-17', end: '2099-08-17' }],
          past_cycles: pastCycles,
          past_tasks: pastCycles,
        })
      }
      if (url.endsWith('/recurring-templates') && method === 'POST') {
        const body = JSON.parse(String(init?.body)) as { title: string; track_as_habit?: boolean; checklist_titles?: string[] }
        const created = {
          ...template,
          id: 10,
          title: body.title,
          mode: 'scheduled' as const,
          cadence: 'Daily',
          track_as_habit: body.track_as_habit,
          checklist_items: (body.checklist_titles ?? []).map((title, position) => ({
            id: position + 100, title, position, track_as_habit: body.track_as_habit ?? false,
          })),
        }
        active = [...active, created]
        return response(created, 201)
      }
      if (url.endsWith('/recurring-templates/9') && method === 'PATCH') {
        const body = JSON.parse(String(init?.body)) as Partial<RecurringTemplate> & { habit_checklist_item_ids?: number[] }
        const edited = { ...active[0], ...body } as RecurringTemplate
        edited.checklist_items = edited.checklist_items.map((item) => ({
          ...item,
          track_as_habit: body.habit_checklist_item_ids?.includes(item.id) ?? body.track_as_habit ?? item.track_as_habit,
        }))
        active = [edited]
        return response(edited)
      }
      if (url.endsWith('/recurring-templates/9/pause')) {
        const next = { ...template, status: 'paused' as const }
        active = []
        paused = [next]
        return response(next)
      }
      throw new Error(`Unexpected request: ${method} ${url}`)
    }) as typeof fetch
  })

  afterEach(() => {
    globalThis.fetch = originalFetch
    window.confirm = originalConfirm
    vi.restoreAllMocks()
  })

  it('opts a new recurrence and its checklist into habit tracking', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><RecurringPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'New recurring task' }))
    await user.type(screen.getByRole('textbox', { name: 'Title' }), 'Morning routine')
    await user.type(screen.getByRole('textbox', { name: 'Checklist (one title per line)' }), 'Stretch')
    await user.click(screen.getByRole('checkbox', { name: 'Track as habit' }))
    await user.click(screen.getByRole('button', { name: 'Create recurrence' }))
    const detail = within(await screen.findByRole('dialog', { name: 'Recurring task series Morning routine' }))
    expect(detail.getByRole('checkbox', { name: 'Track as habit' })).toBeChecked()
    expect(detail.getByRole('checkbox', { name: 'Stretch' })).toBeChecked()
  })

  it('keeps a checklist and its schedule until the checklist is deliberately cleared', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><RecurringPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'New recurring task' }))
    await user.type(screen.getByLabelText('Title'), 'Garden maintenance')
    await user.selectOptions(screen.getByLabelText('Pre-planning'), 'ready_to_plan')
    await user.click(screen.getByLabelText('Track as habit'))
    const checklist = screen.getByLabelText('Checklist (one title per line)')
    await user.type(checklist, 'Water seedlings{Enter}Weed')
    const quota = screen.getByRole('radio', { name: 'Times per period' })
    expect(quota).toBeDisabled()
    expect(quota).toHaveAccessibleDescription(/Checklist items need a schedule/)
    await user.click(quota)
    expect(screen.getByRole('radio', { name: 'On a schedule' })).toBeChecked()
    expect(checklist).toHaveValue('Water seedlings\nWeed')
    expect(screen.getByLabelText('Pre-planning')).toHaveValue('ready_to_plan')
    expect(screen.getByLabelText('Track as habit')).toBeChecked()
    await user.clear(checklist)
    await user.type(checklist, '  {Enter}')
    await user.click(quota)
    expect(quota).toBeChecked()
    expect(screen.queryByLabelText('Checklist (one title per line)')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Track as habit')).toBeChecked()
  })

  it.each(['Sun cream', 'Check\r\ninvoice'])('omits untouched checklist %j on a priority edit', async title => {
    active = [{ ...template, mode: 'scheduled', frequency: 'daily', quota_count: null,
      checklist_items: [{ id: 31, title, position: 0, track_as_habit: true }] }]
    const user = userEvent.setup()
    render(<MemoryRouter><RecurringPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Gym' }))
    await user.click(screen.getByRole('button', { name: 'Edit series' }))
    const form = within(screen.getByRole('dialog', { name: 'Edit Gym' }))
    await user.click(within(form.getByRole('radiogroup', { name: 'Importance' })).getByRole('radio', { name: 'High' }))
    await user.click(form.getByRole('button', { name: 'Save changes' }))
    const request = vi.mocked(globalThis.fetch).mock.calls.find(([, init]) => init?.method === 'PATCH')
    const body = JSON.parse(String(request?.[1]?.body))
    expect(body.importance).toBe('high')
    expect(body).not.toHaveProperty('checklist_titles')
  })

  it('only promises backfill for new series', async () => {
    pastCycles = 7
    const user = userEvent.setup()
    render(<MemoryRouter><RecurringPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Gym' }))
    await user.click(screen.getByRole('button', { name: 'Edit series' }))
    expect(await screen.findByText(/Earlier tasks won’t be created/)).toBeVisible()
    expect(screen.queryByText(/will be backfilled/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Close recurring form' }))
    await user.click(screen.getByRole('button', { name: 'New recurring task' }))
    expect(await screen.findByText(/7 past cycles .*will be backfilled/)).toBeVisible()
  })

  it('leaves unsupported legacy items alone when editing a quota', async () => {
    active = [{ ...template, checklist_items: [{ id: 42, title: 'Journal', position: 0 }] }]
    const user = userEvent.setup()
    render(<MemoryRouter><RecurringPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Gym' }))
    const detail = within(screen.getByRole('dialog', { name: 'Recurring task series Gym' }))
    expect(detail.queryByRole('checkbox', { name: 'Journal' })).not.toBeInTheDocument()
    await user.click(detail.getByRole('button', { name: 'Edit series' }))
    const form = within(screen.getByRole('dialog', { name: 'Edit Gym' }))
    await user.click(form.getByLabelText('Track as habit'))
    await user.click(form.getByRole('button', { name: 'Save changes' }))
    const request = vi.mocked(globalThis.fetch).mock.calls.find(([, init]) => init?.method === 'PATCH')
    const body = JSON.parse(String(request?.[1]?.body))
    expect(body.track_as_habit).toBe(true)
    expect(body).not.toHaveProperty('checklist_titles')
  })

  it('updates a single item in recurring details and retains the other tracked items', async () => {
    active = [{
      ...template,
      mode: 'scheduled',
      track_as_habit: false,
      checklist_items: [
        { id: 31, title: 'Stretch', position: 0, track_as_habit: true },
        { id: 42, title: 'Journal', position: 1, track_as_habit: false },
      ],
    }]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring&recurring=9']}><RecurringPage /></MemoryRouter>)
    const dialog = within(await screen.findByRole('dialog', { name: 'Recurring task series Gym' }))
    await user.click(dialog.getByRole('checkbox', { name: 'Journal' }))

    expect(await dialog.findByText('2 of 2 checklist items tracked')).toBeInTheDocument()
    expect(dialog.getByRole('checkbox', { name: 'Track as habit' })).not.toBeChecked()
    expect(dialog.getByRole('checkbox', { name: 'Stretch' })).toBeChecked()
    await user.click(dialog.getByRole('checkbox', { name: 'Track as habit' }))
    await waitFor(() => expect(dialog.getByRole('checkbox', { name: 'Track as habit' })).toBeChecked())
    await user.click(dialog.getByRole('checkbox', { name: 'Track as habit' }))
    expect(await dialog.findByText('0 of 2 checklist items tracked')).toBeInTheDocument()
  })

  it('opens a paused series from its history link', async () => {
    paused = [{ ...template, status: 'paused' }]
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring&recurring=9&status=paused']}><RecurringPage /></MemoryRouter>)
    expect(await screen.findByRole('dialog', { name: 'Recurring task series Gym' })).toBeInTheDocument()
  })

  it('keeps a recurrence draft and selection when nested help opens and closes', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><RecurringPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'New recurring task' }))
    await user.type(screen.getByRole('textbox', { name: 'Title' }), 'Draft routine')
    await user.selectOptions(screen.getByLabelText('Pre-planning'), 'ready_to_plan')
    expect(screen.queryByText('Add each occurrence to Ready to Plan on its date, without assigning a time.')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Help: Pre-planning' }))
    expect(screen.getByRole('dialog', { name: 'Pre-planning' })).toBeInTheDocument()
    fireEvent(screen.getByRole('dialog', { name: 'Pre-planning' }), new Event('cancel', { cancelable: true }))
    expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('Draft routine')
    expect(screen.getByLabelText('Pre-planning')).toHaveValue('ready_to_plan')
    expect(window.confirm).not.toHaveBeenCalled()
    expect(active).toHaveLength(1)
  })

  it('shows cadence, detail task links, status filters, and lifecycle controls', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)

    expect(await screen.findByText('3 times per week')).toBeInTheDocument()
    expect(await screen.findByText('Tomorrow')).toBeInTheDocument()
    const sidebar = screen.getByRole('complementary', { name: 'Task lists and projects' })
    expect(within(sidebar).getByRole('button', { name: 'All Tasks' })).toBeInTheDocument()
    expect(within(sidebar).getByRole('link', { name: 'Recurring' })).toHaveClass('bg-surface-container-high')
    await user.click(screen.getByRole('button', { name: 'Gym' }))
    const detail = screen.getByRole('dialog', { name: 'Recurring task series Gym' })
    expect(within(detail).getByText('Next five')).toBeInTheDocument()
    expect(within(detail).getByRole('link', { name: /Gym/ })).toHaveAttribute('href', '/battle-plan?task=17')
    await user.click(within(detail).getByRole('button', { name: 'Close recurring details' }))

    const actions = screen.getByLabelText('Actions for Gym')
    await user.click(actions)
    const edit = screen.getByRole('button', { name: 'Edit' })
    edit.focus()
    await user.keyboard('{Escape}')
    expect(edit).not.toBeVisible()
    expect(actions).toHaveFocus()
    await user.click(actions)
    await user.click(screen.getByRole('button', { name: 'Pause' }))
    await waitFor(() => expect(active).toHaveLength(0))
    await user.click(screen.getByRole('button', { name: 'Paused' }))
    expect(await screen.findByText('Gym')).toBeInTheDocument()
    await user.click(screen.getByLabelText('Actions for Gym'))
    expect(screen.getByRole('button', { name: 'Resume' })).toBeInTheDocument()
  })

  it('shows persisted Recurring Pre-planning Schedule details', async () => {
    // Dates render in the viewer's locale; pin it so the literal below holds on any machine.
    const RealDateTimeFormat = Intl.DateTimeFormat
    vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(function (_locales, options) {
      return new RealDateTimeFormat('en-GB', options)
    } as typeof Intl.DateTimeFormat)
    active = [{
      ...template,
      mode: 'scheduled',
      frequency: 'weekly',
      weekdays: [0, 2],
      quota_count: null,
      cadence: 'Every week on Mon, Wed',
      track_as_habit: true,
      preplanning_schedule: { slots: [
        { id: 31, key: 'morning', position: 0, weekday: 0, start_minute: 480, end_minute: 540 },
        { id: 32, key: 'afternoon', position: 1, weekday: 2, start_minute: 900, end_minute: 1440 },
      ], unavailable_slots: [
        { date: '2026-08-19', slot_key: 'afternoon', start_minute: 900, end_minute: 1440 },
      ] },
    }]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)

    expect(await screen.findByText('Habit')).toBeInTheDocument()
    expect(screen.getByText('Pre-planned')).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Gym' }))

    const detail = screen.getByRole('dialog', { name: 'Recurring task series Gym' })
    const schedule = within(detail).getByRole('region', { name: 'Recurring Pre-planning Schedule' })
    expect(within(schedule).getByText('Mon · 08:00–09:00')).toBeInTheDocument()
    expect(within(schedule).getByText('Wed · 15:00–00:00')).toBeInTheDocument()
    expect(within(schedule).getByRole('status')).toHaveTextContent('Unavailable on 19 Aug 2026, 15:00–00:00')
  })

  it('links conflicting dates and explicitly queues only today through coordinated readiness', async () => {
    active = [{ ...template, preplanning_schedule: { slots: [], unavailable_slots: [
      { task_id: 17, task_title: 'Gym today', reason: 'planned_block_overlap', date: applicationToday, slot_key: 'today', start_minute: 900, end_minute: 960 },
      { task_id: 18, task_title: 'Gym future', reason: 'planned_block_overlap', date: '2099-08-18', slot_key: 'future', start_minute: 900, end_minute: 960 },
    ] } }]
    const previousFetch = globalThis.fetch
    let ready = false
    globalThis.fetch = vi.fn(async (input, init) => {
      const url = String(input)
      const task = { id: 17, title: 'Gym today', status: 'open', ready_to_plan: ready, version: ready ? 2 : 1 }
      if (url.includes('/tasks?state=active')) return response({ items: [task], timezone: 'UTC', server_now_iso: `${applicationToday}T12:00:00Z` })
      if (url.endsWith('/tasks/17') && init?.method === 'PATCH') {
        ready = JSON.parse(String(init.body)).ready_to_plan
        return response({ ...task, ready_to_plan: ready, version: 2 })
      }
      return previousFetch(input, init)
    })
    const user = userEvent.setup()
    render(<MemoryRouter><RecurringPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Gym' }))
    expect(screen.getByText('2 planned slots need attention')).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: 'View day' })
    expect(links.map(link => link.getAttribute('href'))).toEqual([`/day/${applicationToday}`, '/day/2099-08-18'])
    expect(screen.getAllByRole('button', { name: 'Add to Ready to Plan' })).toHaveLength(1)
    await user.click(screen.getByRole('button', { name: 'Add to Ready to Plan' }))
    expect(await screen.findByRole('button', { name: 'Added to Ready to Plan' })).toBeDisabled()
    expect(ready).toBe(true)
  })

  it('creates queue preplanning without time slots, even after switching from Planned time', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)
    await screen.findByText('3 times per week')
    await user.click(screen.getByRole('button', { name: 'New recurring task' }))
    const form = screen.getByRole('dialog', { name: 'New recurring task' })
    await user.type(within(form).getByLabelText('Title'), 'Queued routine')
    await user.selectOptions(within(form).getByLabelText('Pre-planning'), 'planned_time')
    await user.clear(within(form).getByLabelText('Pre-planning start'))
    await user.selectOptions(within(form).getByLabelText('Pre-planning'), 'ready_to_plan')
    expect(within(form).queryByLabelText('Pre-planning start')).not.toBeInTheDocument()
    await user.click(within(form).getByRole('button', { name: 'Create recurrence' }))
    await screen.findByRole('button', { name: 'Queued routine' })
    const request = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.find(
      ([input, init]) => String(input).endsWith('/recurring-templates') && init?.method === 'POST',
    )
    expect(JSON.parse(String(request?.[1]?.body))).toMatchObject({
      preplanning_mode: 'ready_to_plan', preplanning_schedule: null,
    })
  })

  it('creates a scheduled template from the previewed form', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)
    await screen.findByText('3 times per week')
    await user.click(screen.getByRole('button', { name: 'New recurring task' }))
    const form = screen.getByRole('dialog', { name: 'New recurring task' })
    expect(within(form).getByRole('radio', { name: 'On a schedule' })).toHaveAttribute('aria-checked', 'true')
    await user.click(within(form).getByRole('radio', { name: 'Times per period' }))
    expect(within(form).getByRole('heading', { name: 'The quota' })).toBeInTheDocument()
    expect(within(form).getByText(/3 times per calendar week/)).toBeInTheDocument()
    await user.click(within(form).getByRole('radio', { name: 'On a schedule' }))
    await user.type(within(form).getByLabelText('Title'), 'Morning review')
    await user.selectOptions(within(form).getByLabelText('Pre-planning'), 'planned_time')
    await user.clear(within(form).getByLabelText('Pre-planning start'))
    await user.type(within(form).getByLabelText('Pre-planning start'), '08:30')
    await user.clear(within(form).getByLabelText('Pre-planning end'))
    await user.type(within(form).getByLabelText('Pre-planning end'), '09:15')
    await waitFor(() => expect(within(form).getByText(/Every day, starting/)).toBeInTheDocument())
    await user.click(within(form).getByRole('button', { name: 'Create recurrence' }))
    expect(await screen.findByRole('button', { name: 'Morning review' })).toBeInTheDocument()
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/recurring-templates'),
      expect.objectContaining({ method: 'POST' }),
    )
    const request = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.find(
      ([input, init]) => String(input).endsWith('/recurring-templates') && init?.method === 'POST',
    )
    const requestBody = JSON.parse(String(request?.[1]?.body))
    expect(requestBody).not.toHaveProperty('project_id')
    expect(requestBody.preplanning_schedule).toEqual({
      slots: [{ start_minute: 510, end_minute: 555, weekday: null }],
    })
    expect(within(form).queryByLabelText('Location')).not.toBeInTheDocument()
    expect(window.confirm).not.toHaveBeenCalled()
  })

  it('creates a Planned Block ending at midnight as minute 1440', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)
    await screen.findByText('3 times per week')
    await user.click(screen.getByRole('button', { name: 'New recurring task' }))
    const form = screen.getByRole('dialog', { name: 'New recurring task' })
    await user.type(within(form).getByLabelText('Title'), 'Evening review')
    await user.selectOptions(within(form).getByLabelText('Pre-planning'), 'planned_time')
    await user.clear(within(form).getByLabelText('Pre-planning start'))
    await user.type(within(form).getByLabelText('Pre-planning start'), '23:00')
    await user.clear(within(form).getByLabelText('Pre-planning end'))
    await user.type(within(form).getByLabelText('Pre-planning end'), '00:00')

    await user.click(within(form).getByRole('button', { name: 'Create recurrence' }))

    const request = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.find(
      ([input, init]) => String(input).endsWith('/recurring-templates') && init?.method === 'POST',
    )
    expect(JSON.parse(String(request?.[1]?.body)).preplanning_schedule).toEqual({
      slots: [{ start_minute: 1380, end_minute: 1440, weekday: null }],
    })
  })

  it('edits an existing Recurring Pre-planning Schedule with multiple slots', async () => {
    active = [{
      ...template,
      mode: 'scheduled',
      frequency: 'daily',
      weekdays: [],
      quota_count: null,
      cadence: 'Every day',
      preplanning_schedule: { slots: [
        { id: 31, key: 'morning', position: 0, weekday: null, start_minute: 480, end_minute: 540 },
        { id: 32, key: 'afternoon', position: 1, weekday: null, start_minute: 780, end_minute: 840 },
      ] },
    }]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)
    await screen.findByText('Every day')

    await user.click(screen.getByLabelText('Actions for Gym'))
    await user.click(screen.getByRole('button', { name: 'Edit' }))
    const form = screen.getByRole('dialog', { name: 'Edit Gym' })
    expect(within(form).getByLabelText('Pre-planning start')).toHaveValue('08:00')
    expect(within(form).getByLabelText('Pre-planning start 2')).toHaveValue('13:00')
    await user.clear(within(form).getByLabelText('Pre-planning start'))
    await user.type(within(form).getByLabelText('Pre-planning start'), '08:30')
    await user.click(within(form).getByRole('button', { name: 'Remove pre-planning slot 2' }))
    await user.click(within(form).getByRole('button', { name: 'Add Planned Block slot' }))
    await user.clear(within(form).getByLabelText('Pre-planning start 2'))
    await user.type(within(form).getByLabelText('Pre-planning start 2'), '15:00')
    await user.clear(within(form).getByLabelText('Pre-planning end 2'))
    await user.type(within(form).getByLabelText('Pre-planning end 2'), '16:00')
    await user.click(within(form).getByRole('button', { name: 'Save changes' }))

    const request = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.find(
      ([input, init]) => String(input).endsWith('/recurring-templates/9') && init?.method === 'PATCH',
    )
    const requestBody = JSON.parse(String(request?.[1]?.body))
    expect(requestBody).not.toHaveProperty('mode')
    expect(requestBody.preplanning_schedule).toEqual({
      slots: [
        { key: 'morning', start_minute: 510, end_minute: 540, weekday: null },
        { start_minute: 900, end_minute: 960, weekday: null },
      ],
    })
  })

  it('keeps a loaded status visible without progress until fresh rows arrive', async () => {
    render(<MemoryRouter><RecurringPage /></MemoryRouter>)
    await screen.findByText('3 times per week')
    const refresh = deferred<Response>()
    vi.mocked(globalThis.fetch).mockImplementationOnce(() => refresh.promise)
    fireEvent.click(screen.getByRole('button', { name: 'Active' }))
    expect(screen.queryByText('Loading recurring tasks…')).not.toBeInTheDocument()
    expect(screen.getByText('3 times per week')).toBeInTheDocument()
    await act(async () => refresh.resolve(response([])))
    expect(await screen.findByText('No active recurring tasks')).toBeInTheDocument()
  })

  it('keeps the latest status results when an older request resolves last', async () => {
    const pausedResponse = deferred<Response>()
    const endedResponse = deferred<Response>()
    const baseFetch = globalThis.fetch
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      if (url.includes('/recurring-templates?status=paused')) return pausedResponse.promise
      if (url.includes('/recurring-templates?status=ended')) return endedResponse.promise
      return baseFetch(input, init)
    }) as typeof fetch

    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)
    await screen.findByText('3 times per week')

    await user.click(screen.getByRole('button', { name: 'Paused' }))
    expect(screen.getByText('Loading recurring tasks…')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ended' }))

    endedResponse.resolve(response([{ ...template, id: 11, title: 'Finished review', status: 'ended' }]))
    expect(await screen.findByText('Finished review')).toBeInTheDocument()

    await act(async () => {
      pausedResponse.resolve(response([{ ...template, id: 12, title: 'Stale paused review', status: 'paused' }]))
      await new Promise((resolvePromise) => setTimeout(resolvePromise, 0))
    })
    expect(screen.queryByText('Stale paused review')).not.toBeInTheDocument()
    expect(screen.getByText('Finished review')).toBeInTheDocument()
  })

  it('uses the application day for new recurrence defaults', async () => {
    applicationToday = '1980-02-27'
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)

    await screen.findByText('3 times per week')
    await user.click(screen.getByRole('button', { name: 'New recurring task' }))
    const form = screen.getByRole('dialog', { name: 'New recurring task' })

    expect(within(form).getByLabelText('Start date')).toHaveValue('1980-02-27')

    await user.click(within(form).getByRole('button', { name: 'Weekly' }))
    expect(within(form).getByRole('button', { name: 'Wed' })).toHaveAttribute('aria-pressed', 'true')

    await user.click(within(form).getByRole('button', { name: 'Monthly' }))
    expect(within(form).getByLabelText('Day of month')).toHaveValue(27)
  })

  it('keeps a changed recurrence open when Escape dismissal is rejected', async () => {
    window.confirm = vi.fn(() => false)
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)

    await screen.findByText('3 times per week')
    await user.click(screen.getByRole('button', { name: 'New recurring task' }))
    const form = screen.getByRole('dialog', { name: 'New recurring task' })
    await user.type(within(form).getByLabelText('Title'), 'Unsaved recurrence')
    await user.keyboard('{Escape}')

    expect(screen.getByRole('dialog', { name: 'New recurring task' })).toBeInTheDocument()
    expect(window.confirm).toHaveBeenCalledWith('Discard your unsaved changes?')
    expect(window.confirm).toHaveBeenCalledTimes(1)
  })

  it('closes a pristine recurrence on Escape without prompting', async () => {
    window.confirm = vi.fn(() => false)
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)

    await screen.findByText('3 times per week')
    await user.click(screen.getByRole('button', { name: 'New recurring task' }))
    expect(screen.getByRole('dialog', { name: 'New recurring task' })).toBeInTheDocument()
    await user.keyboard('{Escape}')

    expect(screen.queryByRole('dialog', { name: 'New recurring task' })).not.toBeInTheDocument()
    expect(window.confirm).not.toHaveBeenCalled()
  })

  it('closes a changed recurrence from the close button after one confirmation', async () => {
    window.confirm = vi.fn(() => true)
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?view=recurring']}><RecurringPage /></MemoryRouter>)

    await screen.findByText('3 times per week')
    await user.click(screen.getByRole('button', { name: 'New recurring task' }))
    const form = screen.getByRole('dialog', { name: 'New recurring task' })
    await user.type(within(form).getByLabelText('Title'), 'Unsaved recurrence')
    await user.click(within(form).getByRole('button', { name: 'Close recurring form' }))

    expect(screen.queryByRole('dialog', { name: 'New recurring task' })).not.toBeInTheDocument()
    expect(window.confirm).toHaveBeenCalledWith('Discard your unsaved changes?')
    expect(window.confirm).toHaveBeenCalledTimes(1)
  })
})
