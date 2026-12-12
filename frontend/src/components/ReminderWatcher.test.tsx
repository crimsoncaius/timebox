import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ActivitySnapshot } from '../features/activity/activityRepository'
import { updateLocalReminderSetting } from '../features/settings/localReminders'
import { ReminderWatcher } from './ReminderWatcher'

const reminderApi = vi.hoisted(() => ({
  dueReminders: vi.fn(),
  claimReminder: vi.fn(),
  acknowledgeReminder: vi.fn(),
  releaseReminder: vi.fn(),
}))

vi.mock('../lib/api', () => ({ api: reminderApi }))

const activityListeners = new Set<() => void>()
let activitySnapshot: ActivitySnapshot
vi.mock('../features/activity/activityRepository', async (original) => ({
  ...await original<typeof import('../features/activity/activityRepository')>(),
  getActivityRepository: () => ({
    now: () => Date.now(),
    getSnapshot: () => ({ snapshot: activitySnapshot }),
    subscribe: (callback: () => void) => {
      activityListeners.add(callback)
      return () => activityListeners.delete(callback)
    },
  }),
}))

const reminder = {
  id: 42,
  title: 'Write release notes',
  deadline_date: null,
  deadline_at: null,
  reminder_at: '2099-01-01T12:00:00Z',
}

describe('Task Reminder web delivery', () => {
  let visibility = 'visible'
  const originalVisibility = Object.getOwnPropertyDescriptor(document, 'visibilityState')

  beforeEach(() => {
    visibility = 'visible'
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility })
    reminderApi.dueReminders.mockResolvedValue([reminder])
    reminderApi.claimReminder.mockResolvedValue({ token: 'claim' })
    reminderApi.acknowledgeReminder.mockResolvedValue(undefined)
    reminderApi.releaseReminder.mockResolvedValue(undefined)
  })

  afterEach(() => {
    if (originalVisibility) Object.defineProperty(document, 'visibilityState', originalVisibility)
    else Reflect.deleteProperty(document, 'visibilityState')
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('uses only the in-app presentation while the tab is visible', async () => {
    const browserNotification = vi.fn()
    class MockNotification {
      static permission = 'granted'
      constructor(title: string) { browserNotification(title) }
      close() {}
    }
    vi.stubGlobal('Notification', MockNotification)

    render(<MemoryRouter><ReminderWatcher /></MemoryRouter>)

    expect(await screen.findByText('Write release notes')).toBeInTheDocument()
    await waitFor(() => expect(reminderApi.acknowledgeReminder).toHaveBeenCalledWith(42, reminder.reminder_at, 'claim'))
    expect(browserNotification).not.toHaveBeenCalled()
  })

  it('waits for a hidden tab without browser notifications to become visible', async () => {
    visibility = 'hidden'
    const browserNotification = vi.fn()
    Object.assign(browserNotification, { permission: 'denied' })
    vi.stubGlobal('Notification', browserNotification)
    render(<MemoryRouter><ReminderWatcher /></MemoryRouter>)

    await waitFor(() => expect(reminderApi.dueReminders).toHaveBeenCalled())
    expect(reminderApi.claimReminder).not.toHaveBeenCalled()
    visibility = 'visible'
    fireEvent(document, new Event('visibilitychange'))

    expect(await screen.findByText('Write release notes')).toBeInTheDocument()
    expect(reminderApi.claimReminder).toHaveBeenCalledWith(42, reminder.reminder_at)
  })

  it('uses a browser notification for a hidden tab when permitted', async () => {
    visibility = 'hidden'
    const browserNotification = vi.fn()
    class MockNotification {
      static permission = 'granted'
      constructor(title: string) { browserNotification(title) }
      close() {}
    }
    vi.stubGlobal('Notification', MockNotification)
    render(<MemoryRouter><ReminderWatcher /></MemoryRouter>)

    await waitFor(() => expect(reminderApi.acknowledgeReminder).toHaveBeenCalledWith(42, reminder.reminder_at, 'claim'))
    expect(browserNotification).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('Write release notes')).not.toBeInTheDocument()
  })
})

function LocationReadout() {
  const location = useLocation()
  return <output>{location.pathname}{location.search}</output>
}

describe('Device reminder web delivery', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    reminderApi.dueReminders.mockResolvedValue([])
    activitySnapshot = { protocol: 'activity-online-v1', cursor: 1, server_at: '2026-06-01T08:00:00Z', reporting_timezone: 'UTC', current: null, records: [], plans: [] }
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' })
  })

  afterEach(() => {
    Reflect.deleteProperty(document, 'visibilityState')
    localStorage.clear()
    vi.useRealTimers()
    vi.unstubAllGlobals()
    vi.clearAllMocks()
    vi.restoreAllMocks()
  })

  it.each([
    ['planning', '09:00', 'Plan your day'],
    ['review', '18:00', 'Review your day'],
  ] as const)('presents the %s reminder at device-local time and opens the reporting Day once', async (kind, time, title) => {
    const [hour] = time.split(':').map(Number)
    const due = new Date(2026, 5, 1, hour, 0, 0, 0)
    vi.setSystemTime(new Date(due.getTime() - 5_000))
    updateLocalReminderSetting(kind, { enabled: true, time })
    const element = <MemoryRouter initialEntries={['/settings']}><ReminderWatcher /><LocationReadout /></MemoryRouter>
    const first = render(element)
    expect(screen.queryByText(title)).not.toBeInTheDocument()
    await act(() => vi.advanceTimersByTimeAsync(5_000))
    fireEvent.click(screen.getByText(title))
    expect(screen.getByText(`/day/${due.toISOString().slice(0, 10)}`)).toBeInTheDocument()
    first.unmount()

    render(element)
    await act(() => vi.advanceTimersByTimeAsync(5_000))
    expect(screen.queryByText(title)).not.toBeInTheDocument()
    expect(reminderApi.claimReminder).not.toHaveBeenCalled()
  })

  it('skips missed Daily Reminders and blocks discovered after their start', async () => {
    vi.setSystemTime(new Date(2026, 5, 1, 9, 2))
    updateLocalReminderSetting('planning', { enabled: true })
    updateLocalReminderSetting('plannedBlocks', { enabled: true })
    activitySnapshot.plans = [{
      id: 5, task_type_id: 2, task_id: null, name: 'Already started', note: null,
      start_at: new Date(Date.now() - 60_000).toISOString(),
      end_at: new Date(Date.now() + 60_000).toISOString(),
    }]

    render(<MemoryRouter><ReminderWatcher /></MemoryRouter>)
    await act(() => vi.advanceTimersByTimeAsync(5_000))
    expect(screen.queryByText('Plan your day')).not.toBeInTheDocument()
    expect(screen.queryByText('Already started')).not.toBeInTheDocument()
  })

  it('suppresses a matching Current Activity, re-arms a moved block, and withdraws an adopted reminder', async () => {
    vi.setSystemTime(new Date('2026-06-01T09:55:00Z'))
    updateLocalReminderSetting('plannedBlocks', { enabled: true })
    activitySnapshot.plans = [{
      id: 5, task_type_id: 2, task_id: 43, task_title: 'Write outline', name: null, note: null,
      start_at: '2026-06-01T10:00:00Z', end_at: '2026-06-01T10:30:00Z',
    }]
    const current = {
      id: 1, task_type_id: 2, task_type: { id: 2, name: 'Writing', created_at: '', updated_at: '' }, task_id: 43,
      task: null, planned_block_id: null, name: null, note: null, start_at: '2026-06-01T09:40:00Z',
      end_at: null, created_at: '', updated_at: '',
    }
    activitySnapshot.current = current

    render(<MemoryRouter><ReminderWatcher /></MemoryRouter>)
    await act(() => vi.advanceTimersByTimeAsync(5_000))
    expect(screen.queryByText('Write outline')).not.toBeInTheDocument()

    activitySnapshot.current = null
    await act(() => vi.advanceTimersByTimeAsync(5_000))
    expect(screen.queryByText('Write outline')).not.toBeInTheDocument()
    activitySnapshot.plans = [{ ...activitySnapshot.plans[0], start_at: '2026-06-01T10:01:00Z' }]
    await act(() => vi.advanceTimersByTimeAsync(50_000))
    expect(screen.getByText('Write outline')).toBeInTheDocument()
    expect(screen.getByText('Starts in 5 min')).toBeInTheDocument()

    activitySnapshot.current = { ...current, planned_block_id: 5 }
    act(() => activityListeners.forEach(listener => listener()))
    expect(screen.queryByText('Write outline')).not.toBeInTheDocument()
  })

  it('uses the browser notification in a hidden tab and opens the Planned Block', async () => {
    vi.setSystemTime(new Date('2026-06-01T09:55:00Z'))
    vi.spyOn(window, 'focus').mockImplementation(() => {})
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' })
    const notifications: MockNotification[] = []
    class MockNotification {
      static permission = 'granted'
      onclick?: () => void
      close = vi.fn()
      constructor(title: string, options: NotificationOptions) {
        this.title = title
        this.options = options
        notifications.push(this)
      }
      title: string
      options: NotificationOptions
    }
    vi.stubGlobal('Notification', MockNotification)
    updateLocalReminderSetting('plannedBlocks', { enabled: true })
    activitySnapshot.plans = [{
      id: 77, task_type_id: 2, task_id: null, name: 'Read proposal', note: null,
      start_at: '2026-06-01T10:00:00Z', end_at: '2026-06-01T10:30:00Z',
    }]

    render(<MemoryRouter><ReminderWatcher /><LocationReadout /></MemoryRouter>)
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(notifications).toHaveLength(1)
    const [notification] = notifications
    expect(notification.title).toBe('Read proposal')
    expect(notification.options.body).toBe('Starts in 5 min')
    expect(screen.queryByText('Read proposal')).not.toBeInTheDocument()
    act(() => notification.onclick?.())
    expect(notification.close).toHaveBeenCalledTimes(1)
    expect(screen.getByText('/day/2026-06-01?block=77')).toBeInTheDocument()
  })
})
