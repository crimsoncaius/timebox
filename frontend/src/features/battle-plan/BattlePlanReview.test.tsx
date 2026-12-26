import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { BattlePlanPage } from './BattlePlanPage'

const planner = vi.hoisted(() => {
  const at = '2026-12-16T00:00:00Z'
  const row = { id: 5, title: 'Write report', description: '', status: 'open', position: 0, subtasks: [],
    is_blocked: true, blocking_reason: 'Need receipt', created_at: at, updated_at: at }
  const edit = { local: 5, title: 'Write report', at }
  const view = { data: { tasks: { items: [row], timezone: 'UTC', server_now_iso: at }, projects: [], task_types: [], days: {}, recurring: {} },
    ids: {}, pending: 0, conflicts: [
      { ...edit, operation_id: 'complete', action: { kind: 'complete', target: 5, values: { captured_at: at }, expected: { status: 'in_progress' } } },
      { ...edit, operation_id: 'edit', action: { kind: 'edit', target: 5, values: { description: 'Attempted text' } } }] }
  return { subscribe: () => () => {}, current: () => view, retry: vi.fn() }
})
vi.mock('./plannerSync', async original => ({ ...await original<object>(), plannerSync: planner }))

it('reviews a rejected completion in words and keeps the attempted values of other edits', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json([])))
  render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
  const [completion, edit] = await screen.findAllByRole('alert')
  expect(completion).toHaveTextContent('Could not save “Write report”.')
  expect(completion).toHaveTextContent('Your change: Complete Task · Active → Done')
  expect(completion).toHaveTextContent('In Tasks: To Do · Blocked: Need receipt')
  expect(completion).not.toHaveTextContent('captured_at')
  expect(edit).toHaveTextContent('Attempted text')
  vi.unstubAllGlobals()
})
