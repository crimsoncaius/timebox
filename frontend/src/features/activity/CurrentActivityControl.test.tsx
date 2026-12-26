import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import type { ActualBlock } from '../../lib/api'
import { CurrentActivityControl } from './CurrentActivityControl'
import { ActivityRepository, type ActivitySnapshot } from './activityRepository'

const writing = { id: 1, name: 'Writing', created_at: '', updated_at: '' }
const planning = { ...writing, id: 2, name: 'Planning' }
const current: ActualBlock = {
  id: 12, task_type_id: writing.id, task_type: writing, task_id: null, task: null,
  name: 'Draft a memo', note: 'Original note', planned_block_id: null,
  start_at: '2026-12-11T10:00:12.123456Z', end_at: null, created_at: '', updated_at: '',
}
const earlier = { ...current, id: 11, start_at: '2026-12-11T08:00:00Z', end_at: '2026-12-11T09:00:00Z' }
const linkedTask = { id: 42, title: 'Launch memo', task_type_id: writing.id, status: 'in_progress' } as const

function snapshot(actual = current): ActivitySnapshot {
  return {
    protocol: 'activity-online-v1', offline_ready: true, cursor: 1, server_at: '2026-12-11T12:00:00Z',
    reporting_timezone: 'UTC', current: actual, records: [earlier, actual], task_types: [writing, planning],
  }
}

function response(body: unknown) { return new Response(JSON.stringify(body)) }

async function openPanel(name: RegExp) {
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: /Current Activity: Draft a memo/ }))
  await user.click(within(screen.getByRole('dialog', { name: 'Current Activity' })).getByRole('button', { name }))
  return user
}

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear() })

it('targets the displayed activity when stopping and surfaces a rejected stop', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => response(snapshot())))
  const repository = new ActivityRepository(localStorage, work => work())
  await repository.refresh()
  const command = vi.spyOn(repository, 'command').mockResolvedValue(false)
  render(<CurrentActivityControl repository={repository} />)
  await userEvent.click(screen.getByRole('button', { name: 'Stop current activity now' }))
  expect(command).toHaveBeenCalledWith('stop', undefined, undefined, false, undefined, { targetId: current.id })
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not stop tracking')
})

it('edits start, name, Task Type and Supporting Note through the journal and keeps recording through reload', async () => {
  let online = true
  vi.stubGlobal('fetch', vi.fn(async () => {
    if (!online) throw new Error('Offline')
    return response(snapshot())
  }))
  const repository = new ActivityRepository(localStorage, work => work())
  await repository.refresh()
  online = false
  render(<CurrentActivityControl repository={repository} />)
  const user = await openPanel(/Edit details/)
  expect(screen.queryByLabelText('End time')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
  const start = screen.getByLabelText('Start time')
  fireEvent.change(start, { target: { value: '08:30' } })
  const name = screen.getByLabelText('Block Name (optional)')
  await user.clear(name)
  await user.type(name, 'Review the memo')
  await user.click(screen.getByRole('combobox', { name: 'Task Type' }))
  await user.click(screen.getByRole('option', { name: 'Planning' }))
  const note = screen.getByLabelText('Supporting Note')
  await user.clear(note)
  await user.type(note, 'Check the budget')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('overlaps recorded time')
  expect(name).toHaveValue('Review the memo')
  expect(note).toHaveValue('Check the budget')
  expect(repository.getSnapshot().pending).toBe(false)

  fireEvent.change(start, { target: { value: '10:30' } })
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await screen.findByRole('button', { name: /Current Activity: Review the memo/ })
  const reloaded = new ActivityRepository(localStorage, work => work())
  expect(reloaded.getSnapshot().snapshot?.current).toMatchObject({
    id: current.id, name: 'Review the memo', task_type_id: planning.id, note: 'Check the budget',
    start_at: '2026-12-11T10:30:00.000Z', end_at: null,
  })
  expect(reloaded.getSnapshot().snapshot?.records).toHaveLength(2)
})

it('saves a standalone Supporting Note without rounding the start or closing the running block', async () => {
  let online = false
  let retried
  vi.stubGlobal('fetch', vi.fn(async (input: string, init?: RequestInit) => {
    if (input.endsWith('/activity')) return response(snapshot())
    if (!online) throw new Error('Offline')
    const command = JSON.parse(String(init?.body))
    retried = command
    return response({ ...snapshot({ ...current, note: null }), cursor: 2,
      acknowledgement: { operation_id: command.operation_id, outcome: 'applied' } })
  }))
  const repository = new ActivityRepository(localStorage, work => work())
  render(<CurrentActivityControl repository={repository} />)
  const user = await openPanel(/Notes Supporting Note/)
  const note = screen.getByLabelText('Supporting Note')
  expect(note).toHaveValue('Original note')
  await user.clear(note)
  await user.click(screen.getByRole('button', { name: 'Save note' }))
  await screen.findByRole('dialog', { name: 'Current Activity' })
  expect(repository.getSnapshot().snapshot?.current).toMatchObject({ ...current, note: null, updated_at: expect.any(String) })
  expect(repository.getSnapshot().pending).toBe(true)
  online = true
  const restarted = new ActivityRepository(localStorage, work => work())
  await restarted.refresh()
  expect(retried).toMatchObject({ current_note_only: true, target_id: current.id, clear_fields: ['note'] })
  expect(restarted.getSnapshot().snapshot?.current).toEqual({ ...current, note: null })
  expect(restarted.getSnapshot().pending).toBe(false)
})

it('keeps the draft when the server reports a superseded note', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: string, init?: RequestInit) => {
    if (input.endsWith('/activity')) return response(snapshot())
    const command = JSON.parse(String(init?.body))
    return response({ ...snapshot({ ...current, note: 'Newer correction' }), cursor: 2,
      acknowledgement: { operation_id: command.operation_id, outcome: 'superseded' } })
  }))
  const repository = new ActivityRepository(localStorage, work => work())
  render(<CurrentActivityControl repository={repository} />)
  const user = await openPanel(/Notes Supporting Note/)
  await user.type(screen.getByLabelText('Supporting Note'), ' retained')
  await user.click(screen.getByRole('button', { name: 'Save note' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('You can still copy your text.')
  expect(screen.getByLabelText('Supporting Note')).toHaveValue('Original note retained')
  expect(repository.getSnapshot().snapshot?.current?.note).toBe('Newer correction')
  expect(repository.getSnapshot().pending).toBe(false)
})

it('confirms an online note against its exact running activity without changing its selection', async () => {
  let sent
  vi.stubGlobal('fetch', vi.fn(async (input: string, init?: RequestInit) => {
    if (input.endsWith('/activity')) return response(snapshot())
    const command = JSON.parse(String(init?.body))
    sent = command
    return response({ ...snapshot({ ...current, note: command.note }), cursor: 2,
      acknowledgement: { operation_id: command.operation_id, outcome: 'applied' } })
  }))
  const repository = new ActivityRepository(localStorage, work => work())
  render(<CurrentActivityControl repository={repository} />)
  const user = await openPanel(/Notes Supporting Note/)
  await user.type(screen.getByLabelText('Supporting Note'), ' saved')
  await user.click(screen.getByRole('button', { name: 'Save note' }))
  await screen.findByRole('dialog', { name: 'Current Activity' })
  expect(sent).toMatchObject({ current_note_only: true, target_id: current.id, target_start_at: current.start_at,
    base_cursor: 1, note: 'Original note saved', effective: { mode: 'range', at: current.start_at } })
  for (const key of ['name', 'task_id', 'task_type_id', 'planned_block_id']) expect(sent).not.toHaveProperty(key)
  expect(repository.getSnapshot().snapshot?.current).toEqual({ ...current, note: 'Original note saved' })
  expect(repository.getSnapshot().pending).toBe(false)
})

it('edits only the linked Task Description', async () => {
  const linked = { ...current, task_id: linkedTask.id, task: linkedTask }
  let description = 'A Task Description'
  const fetch = vi.fn(async (input: string, init?: RequestInit) => {
    if (input.endsWith('/activity')) return response(snapshot(linked))
    if (!input.includes(`/tasks/${linkedTask.id}`)) throw new Error('Unexpected request')
    if (init?.method === 'PATCH') description = JSON.parse(String(init.body)).description
    return response({ ...linkedTask, description })
  })
  vi.stubGlobal('fetch', fetch)
  const repository = new ActivityRepository(localStorage, work => work())
  render(<CurrentActivityControl repository={repository} />)
  const user = await openPanel(/Notes Task Description/)
  const field = await screen.findByLabelText('Task Description')
  expect(field).toHaveValue('A Task Description')
  await user.clear(field)
  await user.type(field, 'New Task Description')
  await user.click(screen.getByRole('button', { name: 'Save description' }))
  await screen.findByRole('dialog', { name: 'Current Activity' })
  expect(fetch).toHaveBeenCalledWith(`/api/tasks/${linkedTask.id}/current-description`, expect.objectContaining({
    method: 'PATCH', body: JSON.stringify({ activity_id: current.id, start_at: current.start_at,
      expected_description: 'A Task Description', description: 'New Task Description' }),
  }))
  expect(repository.getSnapshot().snapshot?.current).toEqual(linked)
  expect(repository.getSnapshot().pending).toBe(false)
})

it.each([false, true])('keeps a draft after rejection before Switch refresh (linked %s)', async linked => {
  const original = linked ? { ...current, task_id: linkedTask.id, task: linkedTask } : current
  const other = { ...current, id: 20, name: 'B', note: 'Keep B', start_at: '2026-12-11T11:30:00Z' }
  let saved = snapshot(original)
  let writes = 0
  vi.stubGlobal('fetch', vi.fn(async (input: string, init?: RequestInit) => {
    if (input.endsWith('/activity')) return response(saved)
    if (init?.method === 'PATCH' || init?.method === 'POST') {
      writes++
      saved = { ...snapshot(other), cursor: 2, records: [earlier, { ...original, end_at: other.start_at }, other] }
      return new Response('{"detail":"The Current Activity changed."}', { status: linked ? 409 : 422 })
    }
    return response({ ...linkedTask, description: 'Original' })
  }))
  const repository = new ActivityRepository(localStorage, work => work())
  render(<CurrentActivityControl repository={repository} />)
  const user = await openPanel(/Notes/)
  const field = await screen.findByRole('textbox')
  await user.clear(field)
  await user.type(field, 'Copy this draft')
  const save = screen.getByRole('button', { name: linked ? 'Save description' : 'Save note' })
  await user.click(save)
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('This activity ended'))
  expect(save).toBeDisabled()
  expect(field).toHaveValue('Copy this draft')
  expect(repository.getSnapshot().snapshot?.current).toEqual(other)
  expect(repository.getSnapshot().pending).toBe(false)
  expect(writes).toBe(1)
})

it('retains the draft after Stop refresh until the user confirms discard', async () => {
  let saved = snapshot()
  const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true)
  vi.stubGlobal('confirm', confirm)
  vi.stubGlobal('fetch', vi.fn(async () => response(saved)))
  const repository = new ActivityRepository(localStorage, work => work())
  render(<CurrentActivityControl repository={repository} />)
  const user = await openPanel(/Notes Supporting Note/)
  const field = screen.getByLabelText('Supporting Note')
  await user.type(field, ' retained')
  saved = { ...saved, cursor: 2, current: null, records: [] }
  await act(() => repository.refresh())
  expect(screen.getByRole('alert')).toHaveTextContent('You can still copy your text.')
  expect(screen.getByRole('button', { name: 'Save note' })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(field).toHaveValue('Original note retained')
  await user.click(screen.getByRole('button', { name: 'Close activity notes' }))
  expect(confirm).toHaveBeenCalledTimes(2)
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('shows an archived Task Description as read-only even when the activity snapshot is stale', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: string) => input.endsWith('/activity')
    ? response(snapshot({ ...current, task_id: linkedTask.id, task: linkedTask }))
    : response({ ...linkedTask, archived_at: '2026-12-11T11:00:00Z', description: 'Archive context' })))
  const repository = new ActivityRepository(localStorage, work => work())
  render(<CurrentActivityControl repository={repository} />)
  await openPanel(/Notes Task Description/)
  const description = await screen.findByRole('textbox', { name: 'Task Description' })
  expect(description).toHaveValue('Archive context')
  expect(description).toHaveAttribute('readonly')
  expect(screen.getByText(/linked Task is archived/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Save description' })).toBeNull()
})

it('keeps the draft when the Current Activity ends before submission', async () => {
  let saved = snapshot()
  vi.stubGlobal('fetch', vi.fn(async () => response(saved)))
  const repository = new ActivityRepository(localStorage, work => work())
  render(<CurrentActivityControl repository={repository} />)
  const user = await openPanel(/Edit details/)
  const name = screen.getByLabelText('Block Name (optional)')
  await user.type(name, ' after a remote stop')
  const ended = { ...current, end_at: '2026-12-11T11:30:00Z' }
  saved = { ...saved, cursor: 2, current: null, records: [earlier, ended] }
  await act(() => repository.refresh())
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('changed')
  expect(name).toHaveValue('Draft a memo after a remote stop')
  await waitFor(() => expect(repository.getSnapshot().snapshot?.records[1]).toEqual(ended))
  expect(repository.getSnapshot().pending).toBe(false)
})
