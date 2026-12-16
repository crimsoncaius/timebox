import { expect, it } from 'vitest'
import { project, reconcile } from './plannerSync'

function queued(): Parameters<typeof reconcile>[0] {
  return {
    snapshot: {
      revision: 5, projects: [], task_types: [],
      tasks: { items: [], timezone: 'UTC', server_now_iso: '2026-12-16T00:00:00Z' },
    },
    ids: {}, next: -2,
    edits: ['Original', 'Second', 'Final'].map((title, index, titles) => ({
      operation_id: String(index), local: -1, title, expected_title: titles[index - 1] ?? null,
      created: '2026-12-16T00:00:00Z',
    })),
  }
}

it('keeps the last rename visible across replies and echoes without advancing the snapshot', () => {
  const state = queued()
  const receipt = { operation_id: '0', task_id: 12, revision: 6 }
  expect(project(state)?.tasks.items).toMatchObject([{ id: -1, title: 'Final' }])
  reconcile(state, [receipt])
  expect(state.snapshot?.revision).toBe(5)
  expect(state.edits).toHaveLength(3)
  const confirmed = { ...project(state)!.tasks.items[0], title: 'Original' }
  state.snapshot!.tasks.items = [confirmed]
  state.snapshot!.revision = 6
  reconcile(state, [receipt])
  expect(state.edits).toHaveLength(2)
  expect(project(state)?.tasks.items).toMatchObject([{ id: 12, title: 'Final' }])
  expect(state.snapshot!.tasks.items[0].title).toBe('Original')
  state.edits.forEach(e => { e.rejected = true })
  expect(project(state)?.tasks.items).toMatchObject([{ id: 12, title: 'Original' }])
  expect(state.edits.at(-1)?.title).toBe('Final')
})

it('rejects inconsistent receipt mappings and revisions', () => {
  const state = queued()
  const receipt = { operation_id: '0', task_id: 12, revision: 6 }
  reconcile(state, [receipt])
  expect(() => reconcile(state, [{ ...receipt, task_id: 13 }])).toThrow()
  expect(() => reconcile(state, [{ ...receipt, revision: 7 }])).toThrow()
  expect(() => reconcile(state, [{ ...receipt, operation_id: '1', task_id: 13 }])).toThrow()
})
