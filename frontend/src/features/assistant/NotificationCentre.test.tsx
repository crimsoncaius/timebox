import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { fetchJson } from '../../lib/api/client'
import { NotificationBell, NotificationCentre } from './NotificationCentre'
import { refreshCommands } from './commands'
import { destination, type Notice } from './notifications'

vi.mock('../../lib/api/client', async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }))

const first: Notice = {
  id: 'a',
  run_id: 'run',
  version: 5,
  section: 'attention',
  group: 'Needs attention',
  time: '09:00',
  status: 'question',
  title: 'Gym',
  detail: 'When?',
  unread: true,
  conversation_id: 'chat',
  question: { kind: 'single', prompt: 'When?', options: ['18:00', '19:00'] },
  actions: ['reply', 'cancel'],
  targets: [],
}
const second: Notice = {
  ...first,
  id: 'b',
  run_id: 'new',
  section: 'recent',
  group: 'Today',
  status: 'saved',
  title: 'Read',
  detail: 'Saved',
  question: undefined,
  actions: ['undo', 'dismiss'],
  targets: [{ lane: 'planned', date: '2026-12-25', id: 9 }],
}
const initial = { enabled: true, revision: 7, items: [first, second] }
function Page() {
  const location = useLocation()
  const navigate = useNavigate()
  return (
    <>
      <NotificationBell />
      <button onClick={() => navigate(-1)}>Back</button>
      <output>{location.pathname + location.search}</output>
    </>
  )
}
async function open() {
  vi.mocked(fetchJson).mockResolvedValue(initial)
  render(
    <MemoryRouter>
      <NotificationCentre>
        <Page />
      </NotificationCentre>
    </MemoryRouter>,
  )
  fireEvent.click(await screen.findByLabelText('Notifications, 2 unread'))
  return within(screen.getByRole('complementary', { name: 'Notifications' }))
}
function actions() {
  return vi.mocked(fetchJson).mock.calls.flatMap(([, init]) => (init?.body ? [JSON.parse(String(init.body))] : []))
}
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  vi.clearAllMocks()
})

it('marks only rows visible for one second and cancels the timer on scroll', async () => {
  const observers = new Map<Element, (entries: { intersectionRatio: number }[]) => void>()
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      callback: (entries: { intersectionRatio: number }[]) => void
      constructor(callback: (entries: { intersectionRatio: number }[]) => void) {
        this.callback = callback
      }
      observe(el: Element) {
        observers.set(el, this.callback)
      }
      disconnect() {}
    },
  )
  const centre = await open()
  vi.useFakeTimers()
  const [a, b] = centre.getAllByRole('article').map((node) => observers.get(node)!)
  a([{ intersectionRatio: 1 }])
  await act(() => vi.advanceTimersByTimeAsync(900))
  a([{ intersectionRatio: 0 }])
  b([{ intersectionRatio: 0.8 }])
  await act(() => vi.advanceTimersByTimeAsync(999))
  expect(actions()).toHaveLength(0)
  await act(() => vi.advanceTimersByTimeAsync(1))
  expect(actions()).toEqual([{ action: 'read', items: [{ id: 'b', version: 5 }] }])
})
it('keeps a pending question when clearing completed and ignores a late snapshot', async () => {
  const centre = await open()
  vi.mocked(fetchJson).mockResolvedValueOnce({ ...initial, revision: 8, items: [{ ...first, unread: false }] })
  await act(async () => fireEvent.click(centre.getByText('Clear completed')))
  await act(async () => refreshCommands())
  expect(actions()).toEqual([{ action: 'clear', items: [{ id: 'b', version: 5 }] }])
  expect(centre.queryByText('Read')).toBeNull()
  expect(screen.getByLabelText('Notifications, needs attention')).toBeVisible()
  fireEvent.click(centre.getByText('18:00'))
  expect(actions().at(-1)).toMatchObject({ action: 'reply', items: [{ id: 'a', version: 5 }], message: '18:00' })
})
it('restores a draft on Back from the precise destination', async () => {
  const centre = await open()
  fireEvent.click(centre.getByText('Reply'))
  fireEvent.change(centre.getByLabelText('Reply'), { target: { value: 'Tomorrow' } })
  fireEvent.click(centre.getByText('View'))
  expect(screen.getByText('/day/2026-12-25?block=9')).toBeVisible()
  fireEvent.click(screen.getByText('Back'))
  expect(centre.getByDisplayValue('Tomorrow')).toBeVisible()
  expect(destination({ lane: 'task', id: 12 })).toBe('/battle-plan?task=12')
})

it('leaves edited items disabled and sends only a deliberately selected reversal', async () => {
  const row: Notice = {
    ...second,
    actions: ['undo_selected'],
    undo_options: [
      { key: 'task-1', label: 'Manually edited', safe: false },
      { key: 'task-2', label: 'Pack', safe: true },
      { key: 'block-3', label: 'Lunch', safe: true },
    ],
  }
  vi.mocked(fetchJson).mockResolvedValue({ ...initial, items: [row] })
  render(
    <MemoryRouter>
      <NotificationCentre>
        <Page />
      </NotificationCentre>
    </MemoryRouter>,
  )
  fireEvent.click(await screen.findByLabelText('Notifications, 1 unread'))
  const button = screen.getByRole('button', { name: 'Undo selected' })
  expect(button).toBeDisabled()
  expect(screen.getByRole('checkbox', { name: /Manually edited/ })).toBeDisabled()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Pack' }))
  expect(screen.getByRole('checkbox', { name: 'Lunch' })).not.toBeChecked()
  await act(async () => fireEvent.click(button))
  expect(actions().filter((call) => call.action !== 'read')).toEqual([
    { action: 'undo_selected', items: [{ id: row.id, version: row.version }], message: 'task-2' },
  ])
})

it('resolves only the tasks missing a time without resubmitting the saved plan', async () => {
  const row: Notice = {
    ...second,
    section: 'attention',
    status: 'partial',
    actions: ['undo', 'resolve'],
    detail: 'Planned 2 of 3 tasks.',
    remaining: [{ lane: 'task', id: 27, name: 'Book train' }],
  }
  vi.mocked(fetchJson).mockResolvedValue({ ...initial, items: [row] })
  render(
    <MemoryRouter>
      <NotificationCentre>
        <Page />
      </NotificationCentre>
    </MemoryRouter>,
  )
  fireEvent.click(await screen.findByLabelText('Notifications, 1 unread'))
  await act(async () => fireEvent.click(screen.getByText('Resolve remaining (1)')))
  fireEvent.click(screen.getByText('Book train'))
  expect(screen.getByText('/battle-plan?task=27')).toBeVisible()
  expect(actions().every((call) => call.action === 'read')).toBe(true)
})

it('releases a sticky banner when a reminder is resolved elsewhere', async () => {
  const reminder = { ...second, source: 'reminder', title: 'Library books', status: 'task' }
  const next = { ...reminder, id: 'new', title: 'Collect parcel' }
  vi.mocked(fetchJson).mockResolvedValue({
    ...initial,
    duration: 0,
    items: [],
    links: [reminder],
    alert: reminder,
  })
  render(
    <MemoryRouter>
      <NotificationCentre>
        <Page />
      </NotificationCentre>
    </MemoryRouter>,
  )
  fireEvent.mouseEnter((await screen.findByText('Library books')).closest('section')!)
  vi.mocked(fetchJson).mockResolvedValue({
    ...initial,
    revision: 8,
    duration: 0,
    items: [],
    links: [next],
    alert: next,
  })
  await act(async () => refreshCommands())
  expect(await screen.findByText('Collect parcel')).toBeVisible()
  expect(screen.queryByText('Library books')).toBeNull()
})
