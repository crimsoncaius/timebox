import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ActivityRepository } from './activityRepository'
import { FocusController } from './focusController'
import { FocusHost } from './FocusMode'
import { applyAction, type Action } from '../battle-plan/plannerActions'

// The planner queue as Focus sees it: one projected Task, plus refused edits.
const planner = vi.hoisted(() => {
  const listeners = new Set<() => void>()
  const state = { view: undefined as unknown, sent: [] as unknown[], act: undefined as ((action: unknown) => void) | undefined }
  return { state, set: (view: unknown) => { state.view = view; listeners.forEach(notify => notify()) },
    sync: { subscribe: (notify: () => void) => { listeners.add(notify); return () => { listeners.delete(notify) } },
      current: () => state.view,
      action: async (action: unknown) => { state.act!(action); state.sent.push(action) } } }
})
const activity = vi.hoisted(() => ({ repository: undefined as unknown, controller: undefined as unknown }))
vi.mock('../battle-plan/plannerSync', async original => ({ ...await original<object>(), plannerSync: planner.sync }))
vi.mock('./activityRepository', async original => ({ ...await original<object>(), getActivityRepository: () => activity.repository }))
vi.mock('./focusController', async original => ({ ...await original<object>(), getFocusController: () => activity.controller }))

const at = '2026-09-11T10:00:00Z'
const stamps = { created_at: at, updated_at: at }
const window = (title: string) => ({ projects: [], task_types: [], tasks: { items: [{ id: 18, title: 'Draft quote', description: '', status: 'open',
  subtasks: [{ id: 19, parent_task_id: 18, title, checked: false, effectively_resolved: false, position: 0, ...stamps }] }] } })
const show = (title: string, conflicts: unknown[] = []) => planner.set({ data: window(title), ids: { '-2': 19 }, conflicts })

beforeEach(async () => {
  localStorage.clear()
  planner.state.sent = []
  planner.state.act = action => applyAction(structuredClone((planner.state.view as { data: Parameters<typeof applyAction>[0] }).data),
    action as Action, [], at, true)
  show('Check brief')
  const type = { id: 1, name: 'Writing', ...stamps }
  const current = { id: 7, task_type_id: 1, task_type: type, start_at: at, end_at: null, name: 'Writing', task_id: 18,
    planned_block_id: null, task: { id: 18, title: 'Draft quote' }, note: null, ...stamps }
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ protocol: 'activity-online-v1', offline_ready: true, cursor: 1,
    server_at: at, reporting_timezone: 'UTC', current, records: [current], task_types: [type] })))
  const repository = new ActivityRepository(localStorage, work => work())
  const controller = new FocusController(localStorage)
  Object.assign(activity, { repository, controller })
  await repository.refresh()
  expect(await controller.enter(repository)).toBe(true)
  render(<FocusHost><div>Day content</div></FocusHost>)
})

afterEach(() => {
  cleanup()
  ;(activity.controller as FocusController).exit()
  localStorage.clear()
  vi.unstubAllGlobals()
})

it('queues the title the person saw with a Focus check', async () => {
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Check brief' }))
  await waitFor(() => expect(planner.state.sent).toEqual([{ kind: 'check', target: 19, values: { checked: true },
    expected: { checked: false, title: 'Check brief' } }]))
})

it('asks for review when another tab renames the Subtask before the check is saved', async () => {
  const guard = planner.state.act!
  planner.state.act = action => { show('Send signed quote'); guard(action) }
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Check brief' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('This Subtask changed. Review it before checking.')
  expect(screen.getByRole('checkbox', { name: 'Send signed quote' })).not.toBeChecked()
  expect(planner.state.sent).toEqual([])
})

it('keeps the ordinary message when saving fails for another reason', async () => {
  planner.state.act = () => { throw new Error('Could not save on this device.') }
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Check brief' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not update Subtask.')
})

it('says when the server refused a queued check for a Subtask shown in Focus', async () => {
  const refused = (target: number, expected: object) => [{ action: { kind: 'check', target, values: { checked: true }, expected } }]
  await screen.findByRole('checkbox', { name: 'Check brief' })
  const message = 'A Subtask check wasn’t saved. Review saved changes.'
  act(() => show('Send signed quote', refused(-2, { checked: false, title: 'Check brief' })))
  expect(screen.getByText(message)).toBeVisible()
  act(() => show('Send signed quote', refused(44, { checked: false, title: 'Check brief' })))
  expect(screen.queryByText(message)).toBeNull()
  // Checks from an older queue have no title and stay in the ordinary review list.
  act(() => show('Send signed quote', refused(19, { checked: false })))
  expect(screen.queryByText(message)).toBeNull()
})
