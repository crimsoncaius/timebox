import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ActivityRepository } from './activityRepository'
import { FocusController } from './focusController'
import { FocusHost } from './FocusMode'
import { retireCompletionUndo } from '../../components/useUndoNotice'

const dependencies = vi.hoisted(() => ({
  repository: undefined as ActivityRepository | undefined,
  controller: undefined as FocusController | undefined,
}))

vi.mock('./activityRepository', async importOriginal => {
  const actual = await importOriginal<typeof import('./activityRepository')>()
  return { ...actual, getActivityRepository: () => dependencies.repository! }
})

vi.mock('./focusController', async importOriginal => {
  const actual = await importOriginal<typeof import('./focusController')>()
  return { ...actual, getFocusController: () => dependencies.controller! }
})

const current = {
  id: 7,
  task_type_id: 1,
  task_type: { id: 1, name: 'Writing', created_at: '', updated_at: '' },
  start_at: '2026-09-11T10:00:00Z',
  end_at: null,
  name: 'Writing',
  task_id: null,
  planned_block_id: null,
  task: null,
  note: null,
  created_at: '',
  updated_at: '',
}

beforeEach(async () => {
  localStorage.clear()
  dependencies.repository = new ActivityRepository(localStorage, work => work())
  dependencies.controller = new FocusController(localStorage)
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
    protocol: 'activity-online-v1',
    offline_ready: true,
    cursor: 1,
    server_at: '2026-09-11T10:00:00Z',
    reporting_timezone: 'UTC',
    current,
    records: [current],
    task_types: [current.task_type],
  }), { headers: { 'Content-Type': 'application/json' } })))
  await dependencies.repository.refresh()
  expect(await dependencies.controller.enter(dependencies.repository)).toBe(true)
})

afterEach(() => {
  cleanup()
  dependencies.controller?.exit()
  dependencies.repository = undefined
  dependencies.controller = undefined
  localStorage.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('shows Focus over the routed app and returns to the app after exiting', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  render(<FocusHost><div>Day content</div></FocusHost>)

  const focus = await screen.findByRole('main', { name: 'Focus' })
  expect(focus).toBeVisible()
  expect(screen.getAllByText('Writing')[0]).toBeVisible()
  expect(screen.getByRole('button', { name: 'Exit Focus' })).toBeVisible()
  expect(screen.getByText('Day content').closest('[hidden]')).not.toBeNull()

  screen.getByRole('button', { name: 'Exit Focus' }).click()
  await waitFor(() => expect(screen.queryByRole('main', { name: 'Focus' })).not.toBeInTheDocument())
  expect(screen.getByText('Day content').closest('[hidden]')).toBeNull()
})

// Focus reads its linked Task from the ordinary Task list; one mutable server
// lets a second client edit it between activity refreshes.
async function linkedFocus() {
  const subtask = { id: 19, parent_task_id: 18, title: 'Check brief', checked: false, effectively_resolved: false, position: 0, created_at: '', updated_at: '' }
  const task = { id: 18, title: 'Draft quote', description: 'Old instructions', status: 'in_progress', subtasks: [subtask], session_tasks: [] }
  const server = {
    cursor: 2, clock: Date.parse('2026-09-11T10:00:01Z'), task, running: true, undone: 0,
    checks: [] as { path: string; body: unknown }[],
    list: undefined as (() => Promise<Response>) | undefined,
    check: undefined as (() => Promise<Response>) | undefined,
  }
  const linked = { ...current, task_id: 18, task: { id: 18, title: 'Draft quote' } }
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (path.includes('/tasks?')) return server.list?.() ?? Response.json({ items: [server.task] })
    if (path.endsWith('/tasks/18/complete')) {
      server.running = false; server.cursor++
      server.task = { ...server.task, status: 'completed' }
      return Response.json({ task: server.task, undo_token: 'token-18', removed_planned_block_ids: [40] })
    }
    if (path.endsWith('/tasks/18/undo-completion')) {
      expect(JSON.parse(String(init?.body))).toEqual({ undo_token: 'token-18' })
      server.undone++
      server.task = { ...server.task, status: 'in_progress' }
      return Response.json(server.task)
    }
    if (path.includes('/subtasks/19/')) {
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      server.checks.push({ path, body })
      const latest = server.task.subtasks[0]
      if (body?.expected_title !== latest.title) return Response.json({ detail: 'renamed' }, { status: 409 })
      const next = { ...latest, checked: path.endsWith('/check') }
      server.task = { ...server.task, subtasks: [next] }
      return server.check?.() ?? Response.json(next)
    }
    server.clock += 1000
    return Response.json({ protocol: 'activity-online-v1', offline_ready: true, cursor: server.cursor,
      server_at: new Date(server.clock).toISOString(), reporting_timezone: 'UTC', current: server.running ? linked : null,
      records: [linked], task_types: [current.task_type] })
  }))
  await dependencies.repository!.refresh()
  render(<FocusHost><div>Day content</div></FocusHost>)
  await screen.findByRole('checkbox', { name: 'Check brief' })
  const rename = () => { server.task = { ...server.task, title: 'Send final quote', description: 'New instructions',
    subtasks: [{ ...server.task.subtasks[0], title: 'Send signed quote' }] } }
  const refresh = () => act(async () => { await dependencies.repository!.refresh() })
  return { server, rename, refresh }
}

it('keeps the completion Undo on Day after completing the Task ends Focus', async () => {
  const { server, refresh } = await linkedFocus()
  fireEvent.click(screen.getByRole('button', { name: 'Complete Task' }))
  await screen.findByRole('status', { name: 'Task completion undo' })
  await refresh()
  await waitFor(() => expect(screen.queryByRole('main', { name: 'Focus' })).toBeNull())
  const notice = screen.getByRole('status', { name: 'Task completion undo' })
  expect(notice).toBeVisible()
  expect(notice).toHaveTextContent('Draft quote completed')
  const changed = vi.fn()
  window.addEventListener('timebox:focus-task-changed', changed)
  fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
  await waitFor(() => expect(screen.queryByRole('status', { name: 'Task completion undo' })).toBeNull())
  expect(server.undone).toBe(1)
  expect(changed).toHaveBeenCalledTimes(1)
  window.removeEventListener('timebox:focus-task-changed', changed)
  expect(screen.queryByRole('main', { name: 'Focus' })).toBeNull()
})

it('withdraws the completion Undo when the Task is reopened from Tasks', async () => {
  const { server } = await linkedFocus()
  fireEvent.click(screen.getByRole('button', { name: 'Complete Task' }))
  await screen.findByRole('status', { name: 'Task completion undo' })
  act(() => retireCompletionUndo([40]))
  expect(screen.getByRole('status', { name: 'Task completion undo' })).toBeVisible()
  act(() => retireCompletionUndo([18]))
  expect(screen.queryByRole('status', { name: 'Task completion undo' })).toBeNull()
  expect(server.undone).toBe(0)
})

it('shows renamed instructions and remote checks after an activity refresh', async () => {
  const { server, rename, refresh } = await linkedFocus()
  rename()
  server.task = { ...server.task, subtasks: [{ ...server.task.subtasks[0], checked: true }] }
  await refresh()
  expect(await screen.findByRole('checkbox', { name: 'Send signed quote' })).toBeChecked()
  expect(screen.getByRole('heading', { name: 'Send final quote' })).toBeVisible()
  expect(screen.getByText('New instructions')).toBeVisible()
  expect(screen.queryByText('Check brief')).toBeNull()
})

it('asks for review instead of checking a Subtask renamed since it was shown', async () => {
  const { server, rename } = await linkedFocus()
  rename()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Check brief' }))
  expect(await screen.findByRole('checkbox', { name: 'Send signed quote' })).not.toBeChecked()
  expect(screen.getByRole('alert')).toHaveTextContent('Subtask changed')
  expect(server.checks[0].body).toEqual({ expected_title: 'Check brief' })
  expect(server.task.subtasks[0].checked).toBe(false)
  await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Send signed quote' })).toBeEnabled())
  fireEvent.click(screen.getByRole('checkbox', { name: 'Send signed quote' }))
  await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Send signed quote' })).toBeChecked())
  expect(screen.queryByRole('alert')).toBeNull()
})

it('ignores a Task read that started before the latest check', async () => {
  const { server, refresh } = await linkedFocus()
  let reply!: (response: Response) => void
  const before = Response.json({ items: [server.task] })
  server.list = () => new Promise(resolve => { reply = resolve })
  await refresh()
  const late = reply
  server.list = undefined
  fireEvent.click(screen.getByRole('checkbox', { name: 'Check brief' }))
  await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Check brief' })).toBeChecked())
  await act(async () => { late(before) })
  expect(screen.getByRole('checkbox', { name: 'Check brief' })).toBeChecked()
})

it('keeps the last instructions when a Task refresh fails', async () => {
  const { server, refresh } = await linkedFocus()
  server.list = async () => { throw new Error('Offline') }
  await refresh()
  expect(screen.getByRole('checkbox', { name: 'Check brief' })).toBeVisible()
  expect(screen.getByText('Old instructions')).toBeVisible()
})
