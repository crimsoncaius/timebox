import { afterEach, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { ActivityRepository } from './activityRepository'
import { ActivityTracking } from './ActivityTracking'
import { FocusController, getFocusController } from './focusController'
import { observeFocusWake } from './focusWake'

afterEach(() => { localStorage.clear(); vi.restoreAllMocks(); vi.unstubAllGlobals() })
it.each([['matching', 7, false, true], ['stale', 8, false, false], ['planning', 7, true, false]] as const)('upgrades %s legacy Focus only after online bootstrap and keeps raw recovery data', async (_name, id, planning, active) => {
  const raw = JSON.stringify({ entryAt: '2026-09-11T09:00:00Z', lastConfirmedAt: '2026-09-11T09:30:00Z', lastObservedAt: '2026-09-11T10:00:00Z', activeActualId: id })
  localStorage.setItem('timebox.work-mode.v2', raw)
  const offline = new ActivityRepository(localStorage, work => work())
  const controller = new FocusController(localStorage)
  controller.setPlanning(planning)
  controller.reconcile(offline)
  expect(controller.state.active).toBe(false)
  expect(localStorage.getItem('timebox.work-mode.v2')).toBe(raw)
  const { repository } = await fixture()
  controller.reconcile(repository)
  expect(controller.state.active).toBe(active)
  expect(localStorage.getItem('timebox.focus.v1:/api:legacy-recovery')).toBe(raw)
  controller.exit(); controller.reconcile(repository)
  expect(controller.state.active).toBe(false)
  expect(repository.state.snapshot?.current?.id).toBe(7)
})
async function fixture(running = true) {
  const at = '2026-09-11T10:00:00Z'
  const unspecified = { id: 1, name: 'unspecified', created_at: at, updated_at: at }
  const current = running ? { id: 7, task_type_id: 1, task_type: unspecified, start_at: at, end_at: null, name: null, task_id: null, planned_block_id: null, task: null, note: null, created_at: at, updated_at: at } : null
  const snapshot = { protocol: 'activity-online-v1', offline_ready: true, cursor: 1, server_at: at, reporting_timezone: 'UTC', current, records: current ? [current] : [], task_types: [unspecified, { ...unspecified, id: 2, name: 'Reading' }] }
  vi.stubGlobal('fetch', vi.fn(async (_url, init) => { if (init?.method) throw Error('Offline'); return new Response(JSON.stringify(snapshot)) }))
  const repository = new ActivityRepository(localStorage, work => work())
  await repository.refresh()
  return { repository, snapshot }
}
it('retries incomplete legacy conversion after preference storage recovers', async () => {
  const raw = JSON.stringify({ entryAt: '2026-09-11T10:00:00Z', lastConfirmedAt: '2026-09-11T10:00:00Z', lastObservedAt: '2026-09-11T10:00:00Z', activeActualId: 7 })
  localStorage.setItem('timebox.work-mode.v2', raw)
  const { repository } = await fixture()
  const original = Storage.prototype.setItem
  const failure = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
    if (key === 'timebox.focus.v1:/api') throw new Error('disk full')
    original.call(this, key, value)
  })
  const controller = new FocusController(localStorage)
  controller.reconcile(repository)
  expect(localStorage.getItem('timebox.focus.v1:/api:legacy-recovery')).toBe(raw)
  expect(localStorage.getItem('timebox.focus.v1:/api:legacy-recovery:complete')).toBeNull()
  failure.mockRestore()
  const restarted = new FocusController(localStorage)
  restarted.reconcile(repository)
  expect(restarted.state.active).toBe(true)
  expect(localStorage.getItem('timebox.focus.v1:/api:legacy-recovery:complete')).toBe('1')
  restarted.exit(); restarted.reconcile(repository)
  expect(restarted.state.active).toBe(false)
})
it('retains current identity, persists local Focus without expiry, exits on remote stop and never restarts', async () => {
  const { repository, snapshot } = await fixture()
  const controller = new FocusController(localStorage)
  expect(await controller.enter(repository)).toBe(true)
  expect(repository.state.snapshot?.current?.id).toBe(7)
  const restored = new FocusController(localStorage)
  expect(restored.state.active).toBe(true)
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ...snapshot, cursor: 2, current: null }))))
  await repository.refresh(); restored.reconcile(repository)
  expect(restored.state.active).toBe(false)
  expect(repository.state.snapshot?.current).toBeNull()
})
it('rejects planning and cancels an in-flight entry without deferring or discarding planning', async () => {
  const { repository } = await fixture(false)
  const controller = new FocusController(localStorage)
  controller.setPlanning(true)
  expect(await controller.enter(repository)).toBe(false)
  controller.setPlanning(false)
  let finish!: (value: boolean) => void
  vi.spyOn(repository, 'command').mockImplementation(() => new Promise(resolve => { finish = resolve }))
  const entry = controller.enter(repository)
  controller.setPlanning(true); controller.setPlanning(false); finish(true)
  expect(await entry).toBe(false)
  expect(controller.state.active).toBe(false)
})
it('offers Switch rather than a naming question for an unnamed unspecified activity, with no Stop in Focus', async () => {
  const { repository } = await fixture()
  render(<ActivityTracking repository={repository} taskTypes={[]} onChanged={() => {}} focus />)
  expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
  expect(screen.queryByText('What are you doing right now?')).toBeNull()
  expect(screen.getByRole('button', { name: 'Switch' })).toBeEnabled()
  await act(async () => {})
})
it('asks for a Task Type before entering Focus with nothing running and no covering Planned Block', async () => {
  const { repository } = await fixture(false)
  const controller = getFocusController()
  const view = render(<ActivityTracking repository={repository} taskTypes={[]} onChanged={() => {}} />)
  fireEvent.click(screen.getByRole('button', { name: 'Focus' }))
  expect(screen.getByRole('button', { name: 'Focus' })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(controller.state.active).toBe(false)
  expect(repository.state.snapshot?.current).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Focus' }))
  fireEvent.focus(screen.getByLabelText('Task Type'))
  fireEvent.change(screen.getByLabelText('Task Type'), { target: { value: 'Reading' } })
  fireEvent.click(screen.getByRole('option', { name: 'Reading' }))
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(controller.state.active).toBe(true))
  expect(repository.state.snapshot?.current?.task_type_id).toBe(2)
  controller.exit()
  view.unmount()
})
it('releases a stale pending wake request and reacquires only for visible Focus', async () => {
  let visible = 'visible'
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visible as DocumentVisibilityState)
  const release = vi.fn(async () => {}), explain = vi.fn()
  let resolve!: (value: WakeLockSentinel) => void
  const request = vi.fn(() => new Promise<WakeLockSentinel>(r => { resolve = r }))
  Object.defineProperty(navigator, 'wakeLock', { configurable: true, value: { request } })
  const stop = observeFocusWake(true, explain)
  visible = 'hidden'; document.dispatchEvent(new Event('visibilitychange'))
  resolve({ release, addEventListener: vi.fn() } as unknown as WakeLockSentinel)
  await Promise.resolve(); expect(release).toHaveBeenCalledTimes(1)
  visible = 'visible'; document.dispatchEvent(new Event('visibilitychange')); expect(request).toHaveBeenCalledTimes(2)
  stop(); resolve({ release, addEventListener: vi.fn() } as unknown as WakeLockSentinel)
  await Promise.resolve(); expect(release).toHaveBeenCalledTimes(2)
})

it('requests no wake for ordinary tracking or off setting, and quietly tolerates refusal', async () => {
  const request = vi.fn(async () => { throw Error('Battery policy') }), explain = vi.fn()
  Object.defineProperty(navigator, 'wakeLock', { configurable: true, value: { request } })
  const off = observeFocusWake(false, explain)
  expect(request).not.toHaveBeenCalled(); off()
  const enabled = observeFocusWake(true, explain)
  await Promise.resolve()
  expect(explain).toHaveBeenCalledWith('The display may sleep. Focus and recording continue.')
  enabled()
})

it.each([true, false])('Plan mode and Focus in an older tab keep the display setting saved elsewhere (%s)', async wake => {
  const { repository } = await fixture()
  new FocusController(localStorage).setWake(!wake)
  const older = new FocusController(localStorage), newer = new FocusController(localStorage)
  const saved = () => new FocusController(localStorage).state
  newer.setWake(wake)
  older.setPlanning(true); older.setPlanning(false)
  expect(saved()).toMatchObject({ active: false, wake })
  await older.enter(repository)
  expect(saved()).toMatchObject({ active: true, wake })
  newer.setWake(!wake)
  expect(saved()).toMatchObject({ active: true, wake: !wake })
  older.exit()
  expect(saved()).toMatchObject({ active: false, wake: !wake })
})

it('follows a display setting saved in another tab without leaving Focus', async () => {
  const { repository } = await fixture()
  const older = new FocusController(localStorage), listener = vi.fn()
  await older.enter(repository)
  older.subscribe(listener)
  const key = 'timebox.focus.v1:/api'
  localStorage.setItem(key, JSON.stringify({ active: false, wake: false }))
  window.dispatchEvent(new StorageEvent('storage', { key }))
  expect(older.state).toMatchObject({ active: true, wake: false })
  expect(listener).toHaveBeenCalledTimes(1)
})
