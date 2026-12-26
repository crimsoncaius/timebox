import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChronicleDay } from '../../lib/api'
import { HistoryPage } from './HistoryPage'

function response(data: unknown) {
  return new Response(JSON.stringify(data), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('HistoryPage', () => {
  const originalFetch = globalThis.fetch
  let days: ChronicleDay[]

  beforeEach(() => {
    localStorage.clear()
    days = []
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      if (url.includes('/health')) {
        return response({ status: 'ok', today: '1980-02-27', timezone: 'Pacific/Kiritimati' })
      }
      if (url.includes('/trends?')) return response({ start: '1980-02-25', end: '1980-03-02', today: '1980-02-27', timezone: 'Pacific/Kiritimati', captured_at: '1980-02-27T00:00:00Z', duration_seconds: 0, types: [] })
      if (url.includes('/days/chronicle')) {
        const month = new URL(url, 'http://localhost').searchParams.get('month') ?? '1980-02'
        return response({ month, today: '1980-02-27', days: days.filter(day => day.date.startsWith(month)) })
      }
      throw new Error(`Unexpected request: GET ${url}`)
    }) as typeof fetch
  })

  afterEach(() => {
    globalThis.fetch = originalFetch
    vi.restoreAllMocks()
  })

  it('opens optional calendar help without changing the selected month', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><HistoryPage /></MemoryRouter>)
    await screen.findByTestId('chronicle-month-heading')
    await user.click(screen.getByRole('button', { name: 'Previous month' }))
    expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('January 1980')
    const copy = 'Browse planned, recorded, and completed days through today. Any date opens in Day.'
    expect(screen.queryByText(copy)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Help: Calendar' }))
    expect(screen.getByText(copy)).toBeVisible()
    fireEvent(screen.getByRole('dialog', { name: 'Calendar' }), new Event('cancel', { cancelable: true }))
    expect(screen.getByTestId('chronicle-month-heading')).toHaveTextContent('January 1980')
  })

  it('switches between the Calendar and Trends views', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/history']}><HistoryPage /></MemoryRouter>)

    expect(await screen.findByTestId('chronicle-month-heading')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Calendar' })).toHaveAttribute('aria-selected', 'true')
    await user.click(screen.getByRole('tab', { name: 'Trends' }))
    expect(screen.getByRole('heading', { level: 1, name: 'Chronicle' })).toBeInTheDocument()
    expect(await screen.findByText('No recorded time in this range.')).toBeInTheDocument()
    expect(screen.queryByTestId('chronicle-month-heading')).not.toBeInTheDocument()
  })

  it('opens Trends directly from its URL', async () => {
    render(<MemoryRouter initialEntries={['/history?view=trends']}><HistoryPage /></MemoryRouter>)

    expect(await screen.findByRole('tab', { name: 'Trends' })).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByText('No recorded time in this range.')).toBeInTheDocument()
  })

  it('opens the Assistant card range in a custom Trends report', async () => {
    render(<MemoryRouter initialEntries={['/history?view=trends&start=1980-02-20&end=1980-02-26']}><HistoryPage /></MemoryRouter>)

    expect(await screen.findByText('No recorded time in this range.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Custom' })).toHaveAttribute('aria-pressed', 'true')
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringContaining('/trends?period=custom&start=1980-02-20&end=1980-02-26'), expect.anything())
  })

  it('keeps the month requested by an Assistant link after visiting Trends', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/history?date=1980-01-17']}><HistoryPage /></MemoryRouter>)
    expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('January 1980')
    await user.click(screen.getByRole('tab', { name: 'Trends' }))
    await user.click(screen.getByRole('tab', { name: 'Calendar' }))
    expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('January 1980')
  })

  it('refreshes the same month when Trends opens its contributing days', async () => {
    const date = '1980-02-12'
    const trends = { start: '1980-02-01', end: '1980-02-29', today: '1980-02-27', timezone: 'Pacific/Kiritimati', captured_at: '1980-02-27T00:00:00Z', duration_seconds: 1800,
      types: [{ path: 'work', name: 'work', duration_seconds: 1800, direct_seconds: 1800, days: { [date]: 1800 }, direct_days: { [date]: 1800 }, children: [] }] }
    const load = globalThis.fetch
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes('/trends?') ? response(trends) : load(input, init)) as typeof fetch
    days = [{ date, planned_count: 1, planned_minutes: 30, actual_count: 0, has_completion: false, actual_blocks: [] }]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/history?date=1980-02-01']}><HistoryPage /></MemoryRouter>)
    expect(await screen.findByText('recorded across 0 active days · 0h 30m planned')).toBeVisible()

    // Another tab records the plan after Calendar has loaded this month.
    days = [{ ...days[0], actual_count: 1, actual_blocks: [{
      date, start_minute: 600, end_minute: 630, duration_minutes: 30,
      actual_block: { id: 4, task_type_id: 3, task_type: { id: 3, name: 'work', created_at: '', updated_at: '' }, task_id: null, task: null, name: null, note: null,
        planned_block_id: 1, start_at: `${date}T10:00:00Z`, end_at: `${date}T10:30:00Z`, created_at: '', updated_at: '' },
    }] }]
    await user.click(screen.getByRole('tab', { name: 'Trends' }))
    await user.click(await screen.findByRole('button', { name: 'Show contributing days for work' }))
    // The old month never appears beside the new highlight.
    expect(screen.queryByText(/recorded across 0 active days/)).not.toBeInTheDocument()
    expect(await screen.findByText('recorded across 1 active day · 0h 30m planned')).toBeVisible()
    expect(screen.getByTestId(`chronicle-day-${date}`)).toHaveAccessibleName(/1 actual block.*work, 0h 30m/)
    await user.click(screen.getByRole('button', { name: 'Clear' }))
    expect(screen.getByText('recorded across 1 active day · 0h 30m planned')).toBeVisible()
  })

  it('announces adjacent dates only from the activity it knows', async () => {
    const outside = '1980-01-31', inside = '1980-02-01'
    const known = { [outside]: 2400, [inside]: 1800 }
    const load = globalThis.fetch
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes('/trends?') ? response({ start: outside, end: inside, today: '1980-02-27', timezone: 'Pacific/Kiritimati', captured_at: '1980-02-27T00:00:00Z', duration_seconds: 4200,
        types: [{ path: 'reading sprint', name: 'reading sprint', duration_seconds: 4200, direct_seconds: 4200, days: known, direct_days: known, children: [] }] }) : load(input, init)) as typeof fetch
    days = [
      { date: '1980-01-30', planned_count: 1, planned_minutes: 45, actual_count: 0, has_completion: false, actual_blocks: [] },
      ...Object.entries(known).map(([date, seconds]) => ({
        date, planned_count: 0, planned_minutes: 0, actual_count: 1, has_completion: false,
        actual_blocks: [{ date, start_minute: 0, end_minute: seconds / 60, duration_minutes: seconds / 60,
          actual_block: { id: 4, task_type_id: 3, task_type: { id: 3, name: 'reading sprint', created_at: '', updated_at: '' }, task_id: null, task: null, name: null, note: null,
            planned_block_id: null, start_at: '1980-01-31T23:20:00Z', end_at: '1980-02-01T00:30:00Z', created_at: '', updated_at: '' } }],
      })),
    ]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/history?view=trends']}><HistoryPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Show contributing days for reading sprint' }))
    const day = (date: string) => screen.getByTestId(`chronicle-day-${date}`)

    expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('February 1980')
    expect(day(outside)).toHaveAccessibleName('1980-01-31, reading sprint, 0h 40m')
    expect(day(inside)).toHaveAccessibleName(/1 actual block.*reading sprint, 0h 30m/)
    expect(day('1980-01-30')).toHaveAccessibleName('1980-01-30, Chronicle activity not loaded')
    expect(day('1980-02-02')).toHaveAccessibleName('1980-02-02, no Chronicle activity')

    await user.click(screen.getByRole('button', { name: 'Previous month' }))
    expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('January 1980')
    expect(day(outside)).toHaveAccessibleName(/1 actual block.*reading sprint, 0h 40m/)
    expect(day(inside)).toHaveAccessibleName('1980-02-01, reading sprint, 0h 30m')
    expect(day('1980-01-30')).toHaveAccessibleName(/1 planned block/)
    expect(day('1980-01-29')).toHaveAccessibleName('1980-01-29, no Chronicle activity')

    await user.click(screen.getByRole('button', { name: 'Clear' }))
    expect(day(outside)).toHaveAccessibleName(/1 actual block/)
    expect(day(inside)).toHaveAccessibleName('1980-02-01, Chronicle activity not loaded')
    expect(day(inside)).toHaveAttribute('href', `/day/${inside}`)
  })

  it('uses the reporting month when the Chronicle has no activity', async () => {
    render(<MemoryRouter initialEntries={['/history']}><HistoryPage /></MemoryRouter>)

    expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('February 1980')
  })

  it('marks Today from the reporting date and shows planned hours on a planned-only day', async () => {
    days = [{ date: '1980-02-27', planned_count: 1, planned_minutes: 90, actual_count: 0, has_completion: false, actual_blocks: [] }]
    render(<MemoryRouter><HistoryPage /></MemoryRouter>)

    const today = await screen.findByRole('link', { name: /1980-02-27, .*1h 30m planned/ })
    expect(today).toHaveAttribute('aria-current', 'date')
    expect(today).toHaveAttribute('href', '/day/1980-02-27')
    expect(today).toHaveTextContent('1h 30m')
    expect(screen.getByText('recorded across 0 active days · 1h 30m planned')).toBeVisible()
  })

  it('returns to the reporting month from an older month and cannot browse ahead', async () => {
    days = [{
      date: '1980-01-12', planned_count: 1, actual_count: 0, has_completion: false, actual_blocks: [],
    }]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/history']}><HistoryPage /></MemoryRouter>)

    expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('February 1980')
    expect(screen.getByRole('button', { name: 'Next month' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Previous month' }))
    expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('January 1980')
    await user.click(screen.getByRole('button', { name: 'This month' }))
    expect(screen.getByTestId('chronicle-month-heading')).toHaveTextContent('February 1980')
  })

  it.each(['Retry', 'This month'])('lets %s recover a failed month without reporting zero time', async action => {
    const user = userEvent.setup()
    days = [{ date: '1980-02-12', planned_count: 1, planned_minutes: 45, actual_count: 0, actual_blocks: [], has_completion: false }]
    const load = globalThis.fetch
    let fail = action === 'Retry'
    globalThis.fetch = vi.fn(async (url, init) => {
      if (fail && String(url).includes('/days/chronicle')) return new Response('', { status: 503 })
      return load(url, init)
    })
    render(<MemoryRouter initialEntries={['/history']}><HistoryPage /></MemoryRouter>)
    if (!fail) {
      await user.click(await screen.findByRole('button', { name: 'Previous month' }))
      expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('January')
      fail = true
      await user.click(screen.getByRole('button', { name: 'This month' }))
    }
    const error = await screen.findByRole('alert')
    expect(screen.queryByText(/No planned, recorded/)).not.toBeInTheDocument()
    expect(screen.queryByText(/recorded across/)).not.toBeInTheDocument()
    fail = false
    await user.click(screen.getByRole('button', { name: action }))
    expect(await screen.findByTestId('chronicle-month-heading')).toHaveTextContent('February')
    expect(screen.getByText(/0h 45m planned/)).toBeInTheDocument()
    expect(error).not.toBeInTheDocument()
  })

  it('adds seconds before formatting the Calendar day and month', async () => {
    const date = '1980-02-12'
    days = [{
      date, planned_count: 0, actual_count: 4, has_completion: false,
      actual_blocks: Array.from({ length: 4 }, (_, index) => ({
        date, start_minute: 600 + Math.floor(index * 0.75), end_minute: 600 + Math.floor((index + 1) * 0.75),
        duration_minutes: 0, duration_seconds: 45,
        actual_block: {
          id: index + 1, task_type_id: 3, task_type: { id: 3, name: 'Writing', created_at: '', updated_at: '' },
          task_id: null, task: null, name: null, note: null, planned_block_id: null,
          start_at: new Date(Date.UTC(1980, 1, 12, 10, 0, index * 45)).toISOString(),
          end_at: new Date(Date.UTC(1980, 1, 12, 10, 0, (index + 1) * 45)).toISOString(),
          created_at: '', updated_at: '',
        },
      })),
    }]
    render(<MemoryRouter initialEntries={['/history']}><HistoryPage /></MemoryRouter>)
    expect(await screen.findAllByText('0h 3m')).toHaveLength(2)
  })

  it('shows a standalone Actual Block Name in Chronicle without unspecified noise', async () => {
    days = [{
      date: '1980-02-12',
      planned_count: 0, actual_count: 1, has_completion: false,
      actual_blocks: [{
        date: '1980-02-12',
        start_minute: 600,
        end_minute: 660,
        duration_minutes: 60,
        actual_block: {
          id: 4,
          task_type_id: 3,
          task_type: { id: 3, name: 'unspecified', created_at: '', updated_at: '' },
          task_id: null,
          task: null,
          name: 'Evening walk',
          note: null,
          planned_block_id: null,
          start_at: '1980-02-12T10:00:00Z',
          end_at: '1980-02-12T11:00:00Z',
          created_at: '',
          updated_at: '',
        },
      }],
    }]
    render(<MemoryRouter initialEntries={['/history']}><HistoryPage /></MemoryRouter>)

    expect(await screen.findByText('Evening walk')).toBeInTheDocument()
    expect(screen.queryByText('unspecified')).not.toBeInTheDocument()
  })

  it('shows a task-backed Actual Block Name ahead of its linked task in Chronicle', async () => {
    days = [{
      date: '1980-02-13',
      planned_count: 0, actual_count: 1, has_completion: false,
      actual_blocks: [{
        date: '1980-02-13',
        start_minute: 600,
        end_minute: 660,
        duration_minutes: 60,
        actual_block: {
          id: 5,
          task_type_id: 4,
          task_type: { id: 4, name: 'Deep work', created_at: '', updated_at: '' },
          task_id: 9,
          task: { id: 9, title: 'Prepare launch', status: 'in_progress', task_type_id: 4 },
          name: 'Outline session',
          note: null,
          planned_block_id: null,
          start_at: '1980-02-13T10:00:00Z',
          end_at: '1980-02-13T11:00:00Z',
          created_at: '',
          updated_at: '',
        },
      }],
    }]
    render(<MemoryRouter initialEntries={['/history']}><HistoryPage /></MemoryRouter>)

    expect(await screen.findByText('Outline session · Deep work')).toBeInTheDocument()
    expect(screen.queryByText('Prepare launch')).not.toBeInTheDocument()
    expect(screen.getByLabelText(/1980-02-13, 0 planned blocks, 1 actual block, Outline session/)).toBeInTheDocument()
  })
})
