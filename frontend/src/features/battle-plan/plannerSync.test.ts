import { expect, it } from 'vitest'
import { applyAction, completionUndo, expectedFields, resolve } from './plannerActions'
import { reviewChange } from './plannerReview'
import { expandWindow, project, reconcile, rejectChain } from './plannerSync'

function queued(): Parameters<typeof reconcile>[0] {
  return {
    snapshot: {
      revision: 5,
      projects: [],
      task_types: [],
      tasks: { items: [], timezone: 'UTC', server_now_iso: '2026-12-16T00:00:00Z' },
    },
    ids: {},
    next: -2,
    edits: ['Original', 'Second', 'Final'].map((title, index, titles) => ({
      operation_id: String(index),
      local: -1,
      title,
      expected_title: titles[index - 1] ?? null,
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
  state.edits.forEach((e) => {
    e.rejected = true
  })
  expect(project(state)?.tasks.items).toMatchObject([{ id: 12, title: 'Original' }])
  expect(state.edits.at(-1)?.title).toBe('Final')
})

it('shares unedited rows and projects only the latest accepted title into linked Days', () => {
  const state = queued()
  const original = { ...project(state)!.tasks.items[0], id: 12, title: 'Original' }
  const other = { ...original, id: 13 }
  const snapshot = state.snapshot!
  snapshot.tasks.items = [original, other]
  const timestamps = { created_at: original.created_at, updated_at: original.updated_at }
  snapshot.days = [{
    id: 1, date: '2026-12-16', ...timestamps, actual_blocks: [], actual_minutes: 0,
    meta: { timezone: 'UTC', today: '2026-12-16', server_now_iso: snapshot.tasks.server_now_iso },
    time_blocks: [{
      id: 10, lane: 'planned', task_id: 12, task: original, task_type_id: 1,
      task_type: { id: 1, name: 'Admin', ...timestamps }, start_minute: 480, end_minute: 500,
      note: null, ...timestamps,
    }],
  }]
  state.ids[-1] = 12
  state.edits.shift()
  state.edits[1].rejected = true
  const view = project(state)!
  expect(view.tasks.items[0].title).toBe('Second')
  expect(view.tasks.items[1]).toBe(other)
  expect(view.days![0].time_blocks[0].task).toBe(view.tasks.items[0])
  expect(snapshot.days[0].time_blocks[0].task?.title).toBe('Original')
  expect(original.title).toBe('Original')
})

it('rejects inconsistent receipt mappings and revisions', () => {
  const state = queued()
  const receipt = { operation_id: '0', task_id: 12, revision: 6 }
  reconcile(state, [receipt])
  expect(() => reconcile(state, [{ ...receipt, task_id: 13 }])).toThrow()
  expect(() => reconcile(state, [{ ...receipt, revision: 7 }])).toThrow()
  expect(() => reconcile(state, [{ ...receipt, operation_id: '1', task_id: 13 }])).toThrow()
})

it('resolves negative references throughout a multi-day receipt without touching other values', () => {
  const state = queued()
  state.edits = [{ ...state.edits[0], createdIds: [-1, -2], action: { kind: 'plan', values: { placements: [] } } }]
  reconcile(state, [{ operation_id: '0', task_id: 21, revision: 6, result: { ids: [21, 22] } }])
  expect(state.ids).toEqual({ '-1': 21, '-2': 22 })
  expect(
    resolve({ kind: 'block_edit', target: -2, values: { task_id: -1, start_minute: -1, note: '-2' } }, state.ids),
  ).toEqual({ kind: 'block_edit', target: 22, values: { task_id: 21, start_minute: -1, note: '-2' } })
})

it('rejects dependent local references and keeps independent changes usable', () => {
  const state = queued()
  const create = state.edits[0]
  state.edits.push(
    {
      ...create,
      operation_id: 'child',
      local: -2,
      createdIds: [-2],
      action: { kind: 'create', values: { parent_id: -1, title: 'Child' } },
    },
    {
      ...create,
      operation_id: 'check',
      local: -2,
      createdIds: [],
      action: { kind: 'check', target: -2, values: { checked: true } },
    },
    { ...create, operation_id: 'other', local: -3, title: 'Other' },
  )
  rejectChain(state, '0')
  expect(state.edits.map((edit) => !!edit.rejected)).toEqual([true, true, true, true, true, false])
  expect(project(state)?.tasks.items.map((t) => t.title)).toEqual(['Other'])
})

it('checks changed fields against the observed values and leaves confirmed rows intact', () => {
  const state = queued()
  const snapshot = project(state)!
  expect(() =>
    applyAction(
      snapshot,
      { kind: 'edit', target: -1, values: { description: 'new' }, expected: { description: 'old' } },
      [],
      '',
      true,
    ),
  ).toThrow()
  applyAction(
    snapshot,
    { kind: 'edit', target: -1, values: { description: 'new' }, expected: { description: '' } },
    [],
    '',
    true,
  )
  expect(snapshot.tasks.items[0]).toMatchObject({ title: 'Final', description: 'new' })
  expect(state.snapshot!.tasks.items).toEqual([])
})

it('applies ordered deltas to the confirmed window, never the pending overlay', () => {
  const state = queued()
  const row = project(state)!.tasks.items[0]
  const previous = state.snapshot!
  previous.token = 'base'
  previous.tasks.items = [1, 2, 3].map(id => ({ ...row, id, title: 'Original' }))
  previous.days = Array.from({ length: 8 }, (_, i) => ({
    id: null, date: '2026-12-1' + i, created_at: null, updated_at: null,
    time_blocks: [], actual_blocks: [], actual_minutes: 0,
    meta: { timezone: 'UTC', today: '2026-12-11', server_now_iso: 'old' },
  }))
  previous.recurring = Object.fromEntries(previous.days.map(day => [day.date, [row]]))
  const delta = {
    revision: 5, base: 'base', task_ids: [3, 2, 4],
    day_clocks: Object.fromEntries(previous.days.map(day => [day.date, 'new'])),
  }
  const reply = {
    ...previous, revision: 7, delta, token: 'next',
    tasks: { ...previous.tasks, items: [2, 4].map(id => ({ ...row, id, title: 'Edited' })) },
    days: [{ ...previous.days[0], id: 10 }], recurring: { '2026-12-10': [] },
  }
  const merged = expandWindow(previous, reply)
  expect(merged.tasks.items.map(t => [t.id, t.title])).toEqual([[3, 'Original'], [2, 'Edited'], [4, 'Edited']])
  expect(merged.days?.[0].id).toBe(10)
  expect(merged.days?.[1].meta.server_now_iso).toBe('new')
  expect(merged.recurring?.['2026-12-10']).toEqual([])
  expect(merged.recurring?.['2026-12-11']).toEqual([row])
  expect(previous.days[1].meta.server_now_iso).toBe('old')
  expect(previous.tasks.items[1].title).toBe('Original')
  expect(() => expandWindow(merged, reply)).toThrow()
  expect(() => expandWindow(previous, { ...reply, delta: { ...delta, task_ids: [9, 2, 4] } })).toThrow()
  expect(() => expandWindow(previous, { ...reply, delta: { ...delta, task_ids: [2, 2, 4] } })).toThrow()
  expect(() => expandWindow(previous, { ...reply, recurring: {} })).toThrow()
})

it('rejects a type creation and its dependent Task without touching unrelated work', () => {
  const state = queued()
  const base = state.edits[0]
  state.edits = [
    { ...base, operation_id: 'paths', createdIds: [-2, -1],
      action: { kind: 'type_create', values: { name: 'work/docs', paths: ['work', 'work/docs'] } } },
    { ...base, operation_id: 'linked', local: -3, createdIds: [-3],
      action: { kind: 'create', values: { title: 'Linked', task_type_id: -1 } } },
    { ...base, operation_id: 'other', local: -4, title: 'Other' },
  ]
  expect(project(state)?.tasks.items[0].task_type?.name).toBe('work/docs')
  rejectChain(state, 'paths')
  expect(state.edits.map(e => !!e.rejected)).toEqual([true, true, false])
  expect(project(state)?.tasks.items.map(t => t.title)).toEqual(['Other'])
})

it('advances the completion generation on both reopen and a pending Undo pair', () => {
  const state = queued()
  const task = project(state)!.tasks.items[0]
  expect(task.completion_generation).toBe(0)
  state.snapshot!.tasks.items = [{ ...task, id: 5, completion_generation: 3 }]
  const base = { ...state.edits[0], local: 5, createdIds: [] }
  const complete = { kind: 'complete' as const, target: 5, values: { captured_at: base.created } }
  state.edits = [
    { ...base, operation_id: 'first', action: complete },
    { ...base, operation_id: 'reopen', action: { kind: 'reopen', target: 5, values: {} } },
    { ...base, operation_id: 'second', action: complete },
    { ...base, operation_id: 'undo', action: { kind: 'undo', target: 5, values: { operation: 'second', previous: 'open' } } },
  ]
  expect(project(state)!.tasks.items[0]).toMatchObject({ status: 'open', completion_generation: 5 })
  expect(state.snapshot!.tasks.items[0].completion_generation).toBe(3)
})

it('keeps the queued completion for review across a new snapshot and a restart', () => {
  const state = queued()
  const task = project(state)!.tasks.items[0]
  const reminder_at = '2026-12-17T09:00:00Z'
  state.snapshot!.tasks.items = [{ ...task, id: 5, completion_generation: 4, reminder_at }]
  const values = { captured_at: '2026-12-16T00:00:50Z' }
  const expected = { status: 'open', completed_at: null, completion_generation: 3 }
  const action = { kind: 'complete' as const, target: 5, values, expected }
  state.edits = [{ ...state.edits[0], operation_id: 'stale', local: 5, createdIds: [], action }]
  const restored = structuredClone(state)
  expect(project(restored)!.tasks.items[0]).toMatchObject({ status: 'completed', reminder_at: null })
  rejectChain(restored, 'stale')
  expect(restored.edits).toMatchObject([{ action, rejected: true }])
  expect(project(restored)!.tasks.items[0]).toMatchObject({ status: 'open', reminder_at, completion_generation: 4 })
})

it('validates every archive selection before changing the projection', () => {
  const view = project(queued())!
  const row = view.tasks.items[0]
  row.status = 'completed'
  const placements = [{ task_id: row.id, title: row.title }, { task_id: 21, title: 'Other' }]
  const archive = () => applyAction(view, { kind: 'archive', values: { placements } }, [], row.updated_at, true)
  expect(archive).toThrow(/completed tasks changed/)
  expect(view.tasks.items).toEqual([row])
  view.tasks.items.push({ ...row, id: 21, title: 'Other' })
  archive()
  expect(view.tasks.items).toEqual([])
})

const blocked = { is_blocked: true, blocking_reason: 'Need receipt', ready_to_plan: true, reminder_at: '2026-12-17T09:00:00Z' }

it('shows the state before completion while Undo waits for an already saved completion', () => {
  const state = queued()
  const task = project(state)!.tasks.items[0]
  const before = { ...task, id: 5, completion_generation: 3, ...blocked }
  const undo = completionUndo(before, 'saved')
  expect(undo.values).toEqual({ operation: 'saved', previous: 'open', restored: blocked })
  // The completion already left the queue, so only the Undo can say what it restores.
  state.snapshot!.tasks.items = [{ ...before, status: 'completed', completed_at: '2026-12-16T00:00:50Z', is_blocked: false,
    blocking_reason: null, ready_to_plan: false, reminder_at: null }]
  state.edits = [{ ...state.edits[0], operation_id: 'undo', local: 5, createdIds: [], action: undo }]
  const row = project(structuredClone(state))!.tasks.items[0]
  expect(row).toMatchObject({ status: 'open', completed_at: null, completion_generation: 4, ...blocked })
  expect(expectedFields(row, ['title', 'blocking_reason'])).toEqual({
    title: row.title, is_blocked: true, blocking_reason: 'Need receipt' })
})

it('refuses Undo once the Task was reopened', () => {
  const view = project(queued())!
  const row = view.tasks.items[0]
  const undo = completionUndo(row, 'saved')
  expect(() => applyAction(view, undo, [], row.updated_at, true)).toThrow('This Task is no longer completed.')
  row.status = 'completed'
  applyAction(view, undo, [], row.updated_at, true)
  expect(row.status).toBe('open')
})

it('describes a rejected Task change with its saved and current state', () => {
  const state = queued()
  const task = project(state)!.tasks.items[0]
  const row = { ...task, id: 5, title: 'Write report', status: 'open' as const }
  const view = { ...state.snapshot!, tasks: { ...state.snapshot!.tasks, items: [row] } }
  const edit = { ...state.edits[0], local: 5, title: 'Write report', action: {
    kind: 'complete' as const, target: 5, values: { captured_at: '2026-12-16T00:00:50Z' }, expected: { status: 'in_progress' } } }
  expect(reviewChange(edit, view, {})).toEqual({ title: 'Write report', action: 'Complete Task',
    saved: 'Active → Done', current: 'To Do' })
  expect(reviewChange(edit, { ...view, tasks: { ...view.tasks, items: [{ ...row, title: 'Final report', ...blocked }] } }, {}))
    .toMatchObject({ title: 'Final report', current: 'To Do · Blocked: Need receipt' })
  expect(reviewChange(edit, { ...view, tasks: { ...view.tasks, items: [] } }, {}))
    .toMatchObject({ title: 'Write report', current: 'No longer in Tasks' })
  expect(reviewChange({ ...edit, action: { kind: 'edit', target: 5, values: { title: 'New' } } }, view, {})).toBeUndefined()
})

it('shows a queued type path until an explicit choice replaces it and keeps that choice', () => {
  for (const choice of [null, 2]) {
    const state = queued()
    const at = state.edits[0].created
    state.snapshot!.task_types = [{ id: 2, name: 'writing', created_at: at, updated_at: at }]
    state.edits = [{ operation_id: 'create', local: -1, createdIds: [-1], title: 'Call supplier', expected_title: null,
      created: at, action: { kind: 'create', values: { title: 'Call supplier', task_type_path: 'studio/prep' } } }]
    expect(project(state)?.tasks.items).toMatchObject([{ task_type_id: null, task_type: { name: 'studio/prep' } }])
    state.edits.push({ operation_id: 'edit', local: -1, title: 'Call supplier', expected_title: null, created: at,
      action: { kind: 'edit', target: -1, values: { task_type_id: choice }, expected: { task_type_id: null } } })
    expect(project(state)?.tasks.items[0].task_type?.name).toBe(choice ? 'writing' : undefined)
    reconcile(state, [{ operation_id: 'create', task_id: 12, revision: 6, result: { created: [{ task_type_id: 30 }] } }])
    expect(resolve(state.edits[1].action!, state.ids)).toMatchObject({
      target: 12, values: { task_type_id: choice }, expected: { task_type_id: 30 } })
  }
})
