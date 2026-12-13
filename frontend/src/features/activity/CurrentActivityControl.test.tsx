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
  vi.stubGlobal('fetch', vi.fn(async (input: string) => {
    if (input.endsWith('/activity')) return response(snapshot())
    throw new Error('Offline')
  }))
  const repository = new ActivityRepository(localStorage, work => work())
  render(<CurrentActivityControl repository={repository} />)
  const user = await openPanel(/Notes Supporting Note/)
  const note = screen.getByLabelText('Supporting Note')
  expect(note).toHaveValue('Original note')
  await user.clear(note)
  await user.click(screen.getByRole('button', { name: 'Save note' }))
  await screen.findByRole('dialog', { name: 'Current Activity' })
  expect(repository.getSnapshot().snapshot?.current).toMatchObject({ id: current.id, note: null, start_at: current.start_at, end_at: null })
})

it('edits only the linked Task Description', async () => {
  const linked = { ...current, task_id: linkedTask.id, task: linkedTask }
  let description = 'A Task Description'
  const fetch = vi.fn(async (input: string, init?: RequestInit) => {
    if (input.endsWith('/activity')) return response(snapshot(linked))
    if (!input.endsWith(`/tasks/${linkedTask.id}`)) throw new Error('Unexpected request')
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
  expect(fetch).toHaveBeenCalledWith(`/api/tasks/${linkedTask.id}`, expect.objectContaining({ method: 'PATCH', body: '{"description":"New Task Description"}' }))
  expect(repository.getSnapshot().snapshot?.current).toEqual(linked)
  expect(repository.getSnapshot().pending).toBe(false)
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
