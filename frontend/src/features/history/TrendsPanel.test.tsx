import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { TrendsPanel } from './TrendsPanel'
import { canAdvanceTrendRange, nextRangeDraft, shiftTrendRange, showsCurrentTrendRange, trendRangeDayCount, trendRangeHeading, trendRangeLabel, type TrendsReport } from './trends'
import { api } from '../../lib/api'

const report: TrendsReport = {
  start: '2026-09-14', end: '2026-09-20', today: '2026-09-19', timezone: 'Asia/Singapore', captured_at: '2026-09-19T05:00:00Z', duration_seconds: 7200,
  types: [{ path: 'work', name: 'work', duration_seconds: 7200, direct_seconds: 1800, days: { '2026-09-18': 7200 }, direct_days: { '2026-09-18': 1800 }, children: [
    { path: 'work/coding', name: 'coding', duration_seconds: 5400, direct_seconds: 5400, days: { '2026-09-18': 5400 }, direct_days: { '2026-09-18': 5400 }, children: [] },
  ] }],
}
afterEach(() => vi.restoreAllMocks())

it('announces each day of a stacked chart and toggles the planned outline', async () => {
  vi.spyOn(api, 'trends').mockResolvedValue({ ...report, planned_minutes: { '2026-09-18': 150, '2026-09-19': 60 } })
  render(<TrendsPanel active onDrill={() => {}} />)
  const user = userEvent.setup()

  const dailyTotal = await screen.findByRole('img', { name: /Friday, 18 September 2026, 2h 0m recorded, 2h 30m planned, work \/ coding 1h 30m, work 0h 30m/ })
  expect(dailyTotal).toBeVisible()
  expect(screen.getByRole('img', { name: /Saturday, 19 September 2026, Today, 0h 0m recorded, 1h 0m planned/ })).toBeVisible()
  expect(screen.getByRole('img', { name: /Sunday, 20 September 2026, upcoming/ })).toBeVisible()
  expect(screen.getByText('Active days only')).toBeVisible()

  await user.click(screen.getByRole('checkbox', { name: 'Show planned outline' }))
  expect(dailyTotal).toHaveAccessibleName('Friday, 18 September 2026, 2h 0m recorded, work / coding 1h 30m, work 0h 30m')
})

it('expands child totals on the range scale and drills direct time separately', async () => {
  vi.spyOn(api, 'trends').mockResolvedValue(report)
  const onDrill = vi.fn()
  render(<TrendsPanel active onDrill={onDrill} />)
  const user = userEvent.setup()
  expect(await screen.findByTestId('trends-total')).toHaveTextContent('2h 0m')
  await user.click(screen.getByRole('button', { name: 'Week' }))
  expect(screen.getByTestId('trends-total')).toHaveTextContent('2h 0m')
  await user.click(screen.getByRole('button', { name: 'work' }))
  expect(screen.getByText('75.0%')).toBeInTheDocument()
  expect(screen.getByText('25.0%')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Show contributing days for Directly under work' }))
  expect(onDrill).toHaveBeenCalledWith('Directly under work', { '2026-09-18': 1800 }, { period: 'week', start: '2026-09-14', end: '2026-09-20' })
})

it('offers no drill-through for a Day range', async () => {
  vi.spyOn(api, 'trends').mockResolvedValue({ ...report, start: '2026-09-18', end: '2026-09-18' })
  const onDrill = vi.fn()
  render(<TrendsPanel active onDrill={onDrill} />)
  const user = userEvent.setup()
  await screen.findByTestId('trends-total')
  await user.click(screen.getByRole('button', { name: 'Day' }))
  await screen.findByTestId('trends-total')
  expect(screen.queryByRole('button', { name: /Show contributing days/ })).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'work' }))
  expect(screen.getByText('coding')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'coding' })).not.toBeInTheDocument()
  expect(onDrill).not.toHaveBeenCalled()
})

it('labels the drilled range and counts its days', () => {
  expect(trendRangeLabel({ period: 'week', start: '2026-09-21', end: '2026-09-27' })).toBe('Week · Sep 21 – 27')
  expect(trendRangeLabel({ period: 'week', start: '2026-09-28', end: '2026-10-04' })).toBe('Week · Sep 28 – Oct 4')
  expect(trendRangeLabel({ period: 'month', start: '2026-09-01', end: '2026-09-30' })).toBe('Month · September 2026')
  expect(trendRangeLabel({ period: 'custom', start: '2025-12-29', end: '2026-01-04' })).toBe('Custom range · Dec 29, 2025 – Jan 4, 2026')
  expect(trendRangeDayCount({ period: 'week', start: '2026-09-21', end: '2026-09-27' })).toBe(7)
  expect(trendRangeDayCount({ period: 'month', start: '2026-02-01', end: '2026-02-28' })).toBe(28)
})

it('headings the range readably and adds the year only outside the current one', () => {
  expect(trendRangeHeading('day', '2026-09-27', '2026-09-27', '2026-09-27')).toBe('Sun, Sep 27')
  expect(trendRangeHeading('week', '2026-09-21', '2026-09-27', '2026-09-27')).toBe('Sep 21 – 27')
  expect(trendRangeHeading('week', '2026-09-28', '2026-10-04', '2026-09-27')).toBe('Sep 28 – Oct 4')
  expect(trendRangeHeading('month', '2026-09-01', '2026-09-30', '2026-09-27')).toBe('September 2026')
  expect(trendRangeHeading('week', '2025-09-15', '2025-09-21', '2026-09-27')).toBe('Sep 15 – 21, 2025')
  expect(trendRangeHeading('week', '2025-12-29', '2026-01-04', '2026-09-27')).toBe('Dec 29 – Jan 4')
})

it('decides the current-range pill from the anchor so switching periods never flashes', () => {
  expect(showsCurrentTrendRange('week', '', '')).toBe(true)
  expect(showsCurrentTrendRange('week', '2026-09-21', '2026-09-27')).toBe(true)
  expect(showsCurrentTrendRange('week', '2026-09-20', '2026-09-27')).toBe(false)
  expect(showsCurrentTrendRange('month', '2026-09-01', '2026-09-27')).toBe(true)
  expect(showsCurrentTrendRange('month', '2026-08-31', '2026-09-27')).toBe(false)
  expect(showsCurrentTrendRange('day', '2026-09-26', '2026-09-27')).toBe(false)
})

it('uses server date boundaries for navigation and inclusive custom ranges', async () => {
  const get = vi.spyOn(api, 'trends').mockImplementation(async query => query.get('anchor') === '2026-09-07'
    ? { ...report, start: '2026-09-07', end: '2026-09-13' }
    : report)
  render(<TrendsPanel active onDrill={() => {}} />)
  const user = userEvent.setup()
  await screen.findByTestId('trends-total')
  expect(screen.getByRole('button', { name: 'Next week' })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: 'Previous week' }))
  await waitFor(() => expect(get.mock.calls.at(-1)?.[0].get('anchor')).toBe('2026-09-07'))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Next week' })).toBeEnabled())
  expect(screen.getByText('Sep 7 – 13')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Go to this week' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Next week' })).toBeDisabled())
  expect(screen.getByRole('button', { name: 'This week' })).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Custom' }))
  await waitFor(() => expect(get.mock.calls.at(-1)?.[0].get('start')).toBe('2026-09-14'))
  expect(get.mock.calls.at(-1)?.[0].get('end')).toBe('2026-09-19')
  expect(screen.getByText('Sep 14 – 19')).toBeInTheDocument()
  expect(screen.getByText('· 6 days')).toBeInTheDocument()
})

it('chooses custom days on a calendar and shows them only once the last day is picked', async () => {
  const get = vi.spyOn(api, 'trends').mockResolvedValue(report)
  render(<TrendsPanel active onDrill={() => {}} />)
  const user = userEvent.setup()
  await screen.findByTestId('trends-total')
  await user.click(screen.getByRole('button', { name: 'Custom' }))
  await waitFor(() => expect(get.mock.calls.at(-1)?.[0].get('end')).toBe('2026-09-19'))
  const callCount = get.mock.calls.length

  await user.click(screen.getByRole('button', { name: 'Choose days' }))
  expect(screen.getByRole('button', { name: 'Saturday, September 19, 2026, today, last day' })).toHaveFocus()
  expect(screen.getByRole('button', { name: /September 20, 2026/ })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: /September 15, 2026/ }))
  expect(screen.getByRole('button', { name: 'Choose the last day' })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: 'Previous month' }))
  await user.click(screen.getByRole('button', { name: /August 31, 2026/ }))
  await user.click(screen.getByRole('button', { name: 'Next month' }))
  await user.click(screen.getByRole('button', { name: /September 17, 2026/ }))
  expect(get).toHaveBeenCalledTimes(callCount)

  await user.click(screen.getByRole('button', { name: 'Show 18 days' }))
  await waitFor(() => expect(get.mock.calls.at(-1)?.[0].get('start')).toBe('2026-08-31'))
  expect(get.mock.calls.at(-1)?.[0].get('end')).toBe('2026-09-17')
  expect(screen.getByText('Aug 31 – Sep 17')).toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Choose days' }))
  await user.click(screen.getByRole('button', { name: /September 3, 2026/ }))
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(screen.getByText('Aug 31 – Sep 17')).toBeInTheDocument()
  expect(get.mock.calls.at(-1)?.[0].get('start')).toBe('2026-08-31')
})

it('picks the first day, then the last, restarting when an earlier day is tapped', () => {
  expect(nextRangeDraft({ start: '2026-09-14', end: '2026-09-20' }, '2026-09-16')).toEqual({ start: '2026-09-16', end: null })
  expect(nextRangeDraft({ start: '2026-09-16', end: null }, '2026-09-18')).toEqual({ start: '2026-09-16', end: '2026-09-18' })
  expect(nextRangeDraft({ start: '2026-09-16', end: null }, '2026-09-16')).toEqual({ start: '2026-09-16', end: '2026-09-16' })
  expect(nextRangeDraft({ start: '2026-09-16', end: null }, '2026-09-02')).toEqual({ start: '2026-09-02', end: null })
  expect(trendRangeHeading('custom', '2026-08-24', '2026-09-06', '2026-09-27')).toBe('Aug 24 – Sep 6')
  expect(trendRangeHeading('custom', '2025-12-29', '2026-01-04', '2026-09-27')).toBe('Dec 29, 2025 – Jan 4, 2026')
})

it('navigates across leap months and year boundaries without local timezone drift', () => {
  expect(shiftTrendRange('2024-03-01', 'month', -1)).toBe('2024-02-01')
  expect(shiftTrendRange('2026-12-01', 'month', 1)).toBe('2027-01-01')
  expect(shiftTrendRange('2026-01-01', 'day', -1)).toBe('2025-12-31')
  expect(canAdvanceTrendRange('2026-09-18', 'day', '2026-09-19')).toBe(true)
  expect(canAdvanceTrendRange('2026-09-19', 'day', '2026-09-19')).toBe(false)
  expect(canAdvanceTrendRange('2026-09-07', 'week', '2026-09-19')).toBe(true)
  expect(canAdvanceTrendRange('2026-09-14', 'week', '2026-09-19')).toBe(false)
  expect(canAdvanceTrendRange('2026-08-01', 'month', '2026-09-19')).toBe(true)
  expect(canAdvanceTrendRange('2026-09-01', 'month', '2026-09-19')).toBe(false)
})

function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (cause: unknown) => void
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}

it('keeps the newest refresh when older responses for the same range arrive late', async () => {
  const requests: ReturnType<typeof deferred<TrendsReport>>[] = []
  vi.spyOn(api, 'trends').mockImplementation(() => {
    const request = deferred<TrendsReport>()
    requests.push(request)
    return request.promise
  })
  render(<TrendsPanel active onDrill={() => {}} />)
  fireEvent.focus(window)
  fireEvent.focus(window)
  fireEvent.focus(window)
  expect(requests).toHaveLength(4)
  const empty = { ...report, duration_seconds: 0, types: [] }

  // A slow connection still shows whatever has arrived while the newest request is pending.
  await act(async () => requests[1].resolve(empty))
  expect(screen.getByTestId('trends-total')).toHaveTextContent('0h 0m')
  expect(screen.getByRole('status')).toBeInTheDocument()
  await act(async () => requests[3].resolve(report))
  expect(screen.getByTestId('trends-total')).toHaveTextContent('2h 0m')
  await act(async () => requests[0].resolve(empty))
  await act(async () => requests[2].reject(new Error('Offline')))
  expect(screen.getByTestId('trends-total')).toHaveTextContent('2h 0m')
  expect(screen.getByRole('button', { name: 'work' })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
})

it('keeps the report and refreshes it when unchanged custom days are shown again', async () => {
  const get = vi.spyOn(api, 'trends').mockResolvedValue({ ...report, end: '2026-09-19' })
  render(<TrendsPanel active onDrill={() => {}} initialRange={{ start: '2026-09-14', end: '2026-09-19' }} />)
  const user = userEvent.setup()
  await screen.findByTestId('trends-total')
  const calls = get.mock.calls.length
  get.mockResolvedValue({ ...report, end: '2026-09-19', duration_seconds: 9000 })

  await user.click(screen.getByRole('button', { name: 'Choose days' }))
  fireEvent.click(screen.getByRole('button', { name: 'Show 6 days' }))
  expect(screen.getByTestId('trends-total')).toHaveTextContent('2h 0m')
  await waitFor(() => expect(screen.getByTestId('trends-total')).toHaveTextContent('2h 30m'))
  expect(get).toHaveBeenCalledTimes(calls + 1)
})

it('lets a saved range beyond the new Today be corrected without loading another report', async () => {
  let today = '2026-12-25'
  vi.spyOn(api, 'health').mockImplementation(async () => ({ status: 'ok', today, timezone: 'UTC' }))
  const get = vi.spyOn(api, 'trends').mockImplementation(async query => {
    if (query.get('end')! > today) throw new Error('Choose a range no later than Today in the Reporting Time Zone')
    return { ...report, start: query.get('start')!, end: query.get('end')!, today }
  })
  render(<TrendsPanel active onDrill={() => {}} initialRange={{ start: '2026-12-23', end: '2026-12-26' }} />)
  const user = userEvent.setup()
  expect(await screen.findByRole('alert')).toHaveTextContent('Choose a range no later than Today')
  await user.click(screen.getByRole('button', { name: 'Choose days' }))
  expect(screen.getByRole('button', { name: /December 26, 2026/ })).toBeDisabled()
  expect(screen.getByRole('button', { name: /December 25, 2026, today, last day/ })).toBeEnabled()
  expect(screen.getByRole('button', { name: /December 1, 2026/ })).toBeEnabled()
  await user.click(screen.getByRole('button', { name: 'Previous month' }))
  expect(screen.getByRole('button', { name: /November 30, 2026/ })).toBeEnabled()
  await user.click(screen.getByRole('button', { name: 'Show 3 days' }))
  expect(await screen.findByTestId('trends-total')).toBeInTheDocument()
  expect(get.mock.calls.at(-1)?.[0].get('end')).toBe('2026-12-25')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()

  // Today can also move back while a loaded range stays open.
  today = '2026-12-24'
  fireEvent.focus(window)
  expect(await screen.findByRole('alert')).toHaveTextContent('Choose a range no later than Today')
  await user.click(screen.getByRole('button', { name: 'Choose days' }))
  expect(screen.getByRole('button', { name: /December 25, 2026/ })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: 'Show 2 days' }))
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
})

it('drills with the full Task Type path from the name, the duration and direct time', async () => {
  const days = { '2026-09-18': 1800 }
  const branch = (root: string) => ({ path: root, name: root, duration_seconds: 3600, direct_seconds: 0, days: { '2026-09-18': 3600 }, direct_days: {}, children: [
    { path: `${root}/reading`, name: 'reading', duration_seconds: 3600, direct_seconds: 1800, days: { '2026-09-18': 3600 }, direct_days: days, children: [
      { path: `${root}/reading/fiction`, name: 'fiction', duration_seconds: 1800, direct_seconds: 1800, days, direct_days: days, children: [] },
    ] },
  ] })
  vi.spyOn(api, 'trends').mockResolvedValue({ ...report, types: [branch('home'), branch('school')] })
  const onDrill = vi.fn()
  render(<TrendsPanel active onDrill={onDrill} />)
  const user = userEvent.setup()
  for (const root of ['home', 'school']) {
    await user.click(await screen.findByRole('button', { name: root }))
    await user.click(screen.getByRole('button', { name: 'reading' }))
    await user.click(screen.getByRole('button', { name: 'fiction' }))
    await user.click(screen.getByRole('button', { name: 'Show contributing days for fiction' }))
    await user.click(screen.getByRole('button', { name: 'Directly under reading' }))
    await user.click(screen.getByRole('button', { name: 'Show contributing days for Directly under reading' }))
    expect(onDrill.mock.calls.splice(0).map(call => call[0])).toEqual([
      `${root}/reading/fiction`, `${root}/reading/fiction`, `Directly under ${root}/reading`, `Directly under ${root}/reading`,
    ])
    await user.click(screen.getByRole('button', { name: root }))
  }
})
