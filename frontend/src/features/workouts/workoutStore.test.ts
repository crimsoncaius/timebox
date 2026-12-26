import { beforeEach, expect, test, vi } from 'vitest'
import { ApiHttpError, fetchJson } from '../../lib/api/client'
import { preview, type Snapshot, type Workout, type WorkoutSet, type Write } from './workoutModel'
import { WorkoutStore } from './workoutStore'

vi.mock('../../lib/api/client', async original => ({ ...await original<typeof import('../../lib/api/client')>(), fetchJson: vi.fn() }))

type Sent = Write & { revision: number }

const initial: Snapshot = {
  revision: 1, enabled: true, timezone: 'UTC', current: null, habits: [], plans: [],
  types: [{ id: 7, name: 'exercise/gym' }],
  settings: { task_type_ids: [7], unit: 'kg', names: ['Push', 'Pull', 'Legs'], rest_seconds: 90, auto_rest: false,
    rest_overrides: {}, increment: 2.5, habit_id: null, habit_minutes: 20, habit_time_only: true },
  library: { bench: { name: 'Barbell bench press', equipment: 'Barbell', muscle: 'Chest', mode: 'total', aliases: ['flat bench'] } },
  workouts: {},
}
const startTime = '2026-12-24T07:00:00.000Z'
const finishTime = '2026-12-24T07:25:00.000Z'
const set: WorkoutSet = {
  id: 'f883ae63-57d2-4892-8328-ed0a2ae429d5', weight: '70', reps: 10, seconds: null,
  left_reps: null, right_reps: null, unit: 'kg', kind: 'working', done: true, notes: '', completed: null,
}
const { completed, ...entry } = set
void completed

beforeEach(() => {
  localStorage.clear()
  vi.resetAllMocks()
})

test('the offline queue restores a finished workout and preserves its identifiers, order, and times across reload', async () => {
  let server = structuredClone(initial)
  let online = true
  const sent: Sent[] = []
  vi.mocked(fetchJson).mockImplementation(async (_path, init) => {
    if (!online) throw new Error('Offline')
    if (init?.method === 'POST') {
      const write: Sent = JSON.parse(String(init.body))
      sent.push(write)
      server = { ...preview(server, [write]), revision: server.revision + 1 }
    }
    return structuredClone(server)
  })
  const first = new WorkoutStore('example:queue', () => {})
  await first.refresh()
  online = false
  const id = await first.submit({ action: 'start', name: 'Push', expected_current: null }, startTime)
  expect(id).not.toBeNull()
  await first.submit({ action: 'add', workout: id!, exercises: ['bench'] }, startTime)
  await first.submit({ action: 'log', workout: id!, exercise: 'bench', sets: [entry] }, startTime)
  await first.submit({ action: 'finish', workout: id! }, finishTime)
  const restarted = new WorkoutStore('example:queue', () => {})
  expect(restarted.getState().snapshot?.workouts[id!]).toMatchObject({
    status: 'finished', duration_seconds: 1500, exercises: [{ sets: [{ id: set.id, completed: startTime }] }],
  })
  expect(new WorkoutStore('different:account', () => {}).getState().snapshot).toBeNull()
  const pending = restarted.getState().pending.map(item => item.write.operation_id)
  online = true
  await restarted.refresh()
  expect(sent.map(item => item.action)).toEqual(['start', 'add', 'log', 'finish'])
  expect(sent.map(item => item.operation_id)).toEqual(pending)
  expect(sent.map(item => item.at)).toEqual([startTime, startTime, startTime, finishTime])
  expect(restarted.getState().snapshot?.workouts[id!].exercises[0].metrics.volume).toBe(700)
  expect(restarted.getState().pending).toHaveLength(0)
})

test('a stale check rebases an unrelated update and retains a concurrent set edit for review', async () => {
  const workout: Workout = {
    id: 'logged-workout', name: 'Push', notes: '', partial: false, status: 'finished', start: startTime, end: finishTime,
    activity: 19, activity_name: 'Push', task_type_id: 7, intervals: [{ id: 19, start: startTime, end: finishTime }],
    duration_seconds: 1500, resumable: false,
    exercises: [{ id: 'bench', notes: '', sets: [{ ...set, completed: startTime }],
      metrics: { reps: 10, count: 1, seconds: 0, max: 70, volume: 700, best: { '70': 10 }, one_rm: 93.333 }, records: [] }],
  }
  let server: Snapshot = { ...structuredClone(initial), workouts: { [workout.id]: workout } }
  let firstPost = true
  const sent: Sent[] = []
  vi.mocked(fetchJson).mockImplementation(async (_path, init) => {
    if (init?.method === 'POST') {
      const write: Sent = JSON.parse(String(init.body))
      sent.push(write)
      if (firstPost) {
        firstPost = false
        server = { ...server, revision: 2, settings: { ...server.settings, increment: 5 } }
        throw new ApiHttpError(409, 'Workout changed.')
      }
      server = { ...preview(server, [write]), revision: server.revision + 1 }
    }
    return structuredClone(server)
  })
  const store = new WorkoutStore('example:conflicts', () => {})
  await store.refresh()
  const update = await store.submit({ action: 'update', workout: workout.id, notes: 'Good session' })
  await vi.waitFor(() => expect(store.getState().pending).toHaveLength(0))
  expect(sent.map(item => [item.operation_id, item.revision])).toEqual([[update, 1], [update, 2]])
  const preEdit = store.getState().snapshot!.workouts[workout.id].exercises[0].sets[0]
  server = { ...preview(server, [{
    action: 'edit', exercise: 'bench', workout: workout.id, set_id: set.id, sets: [{ ...entry, reps: 11 }],
    at: finishTime, operation_id: 'external',
  }]), revision: 4 }
  await store.submit({ action: 'edit', workout: workout.id, exercise: 'bench', set_id: set.id,
    expected_set: preEdit, sets: [{ ...entry, reps: 12 }] })
  await vi.waitFor(() => expect(store.getState().conflict).toBeTruthy())
  expect(store.getState().snapshot?.workouts[workout.id].exercises[0].sets[0].reps).toBe(12)
  expect(sent).toHaveLength(2)
  await store.review(false, { id: store.getState().conflict!.id, snapshot: store.getServerSnapshot()! })
  await vi.waitFor(() => expect(store.getState().snapshot?.workouts[workout.id].exercises[0].sets[0].reps).toBe(11))
})

test.each([false, true])('enabling a remotely disabled plugin keeps the held set across reload (lost acknowledgement: %s)', async lostAck => {
  const id = crypto.randomUUID()
  const active = preview(initial, [
    { action: 'start', name: 'Push', expected_current: null, at: startTime, operation_id: id },
    { action: 'add', workout: id, exercises: ['bench'], at: startTime, operation_id: crypto.randomUUID() },
  ])
  let server = active
  let online = true
  const sent: Sent[] = []
  let acknowledged: Sent | undefined
  vi.mocked(fetchJson).mockImplementation(async (_path, init) => {
    if (!online) throw new Error('Offline')
    if (init?.method === 'POST') {
      const write: Sent = JSON.parse(String(init.body))
      sent.push(write)
      if (write.action === 'log' && acknowledged) {
        expect(write).toEqual(acknowledged)
        return structuredClone(server)
      }
      server = {
        ...preview(server, [write]), revision: server.revision + 1,
        enabled: write.action === 'configure' ? Boolean(write.settings.enabled) : server.enabled,
      }
      if (lostAck && write.action === 'log') {
        acknowledged = write
        throw new Error('Offline')
      }
    }
    return structuredClone(server.enabled ? server : { ...server, workouts: {}, library: {} })
  })
  const first = new WorkoutStore('example:disabled', () => {})
  await first.refresh()
  online = lostAck
  const logId = await first.submit({ action: 'log', workout: id, exercise: 'bench', sets: [entry] }, startTime)
  await vi.waitFor(() => expect(first.getState().error).toBe('Offline'))

  server = { ...server, enabled: false, revision: server.revision + 1 }
  online = true
  await first.refresh()
  expect(first.getState().conflict?.id).toBe(logId)
  const enableId = await first.submit({ action: 'configure', settings: { enabled: true, task_type_ids: [7] } })
  await vi.waitFor(() => expect(first.getState().snapshot?.enabled).toBe(true))
  expect(sent.map(write => write.operation_id)).toEqual([...(lostAck ? [logId] : []), enableId])

  const reopened = new WorkoutStore('example:disabled', () => {})
  await reopened.refresh()
  expect(reopened.getState().conflict?.id).toBe(logId)
  expect(reopened.getState().pending).toHaveLength(1)
  await reopened.review(true, { id: logId!, snapshot: reopened.getServerSnapshot()! })
  await vi.waitFor(() => expect(reopened.getState().pending).toHaveLength(0))
  expect(sent.map(write => write.operation_id)).toEqual([...(lostAck ? [logId] : []), enableId, logId])
  expect(server.workouts[id].exercises[0].sets.map(set => set.reps)).toEqual([10])
})

test.each(['remove', 'discard'] as const)('offline log then %s accepts the saved set and interval representations', async action => {
  let server = structuredClone(initial)
  let online = true
  const sent: Sent[] = []
  vi.mocked(fetchJson).mockImplementation(async (_path, init) => {
    if (!online) throw new Error('Offline')
    if (init?.method === 'POST') {
      const write: Sent = JSON.parse(String(init.body))
      sent.push(write)
      server = { ...preview(server, [write]), revision: server.revision + 1 }
      if (write.action === 'start') {
        const workout = server.workouts[write.operation_id]
        server.current = 19
        workout.activity = 19
        workout.intervals = [{ id: 19, start: '2026-12-24T07:00:00+00:00', end: null }]
      }
      if (write.action === 'log') {
        const exercise = server.workouts[write.workout].exercises[0]
        exercise.sets = [{ ...exercise.sets[0], completed: '2026-12-24T07:00:00+00:00', weight: '70.000', notes: 'Steady' }]
      }
    }
    return structuredClone(server)
  })
  const store = new WorkoutStore('example:remove-after-log', () => {})
  await store.refresh()
  online = false
  const id = await store.submit({ action: 'start', name: 'Push', expected_current: null }, startTime)
  await store.submit({ action: 'add', workout: id!, exercises: ['bench'] }, startTime)
  await store.submit({ action: 'log', workout: id!, exercise: 'bench', sets: [{ ...entry, notes: ' Steady ' }] }, startTime)
  await store.submit(action === 'remove' ? { action, workout: id!, exercise: 'bench' } : { action, workout: id!, delete_time: true }, finishTime)
  await vi.waitFor(() => expect(store.getState().error).toBe('Offline'))

  const reopened = new WorkoutStore('example:remove-after-log', () => {})
  online = true
  await reopened.refresh()
  expect(sent.map(write => write.action)).toEqual(['start', 'add', 'log', action])
  expect(reopened.getState().pending).toHaveLength(0)
  if (action === 'remove') expect(server.workouts[id!].exercises).toHaveLength(0)
  else expect(server.workouts[id!]).toBeUndefined()
})

test.each(['remove', 'discard'] as const)('keeps %s for review when the saved content or recorded block really changed', async action => {
  const workoutId = crypto.randomUUID()
  const active = preview(initial, [
    { action: 'start', name: 'Push', expected_current: null, at: startTime, operation_id: workoutId },
    { action: 'add', workout: workoutId, exercises: ['bench'], at: startTime, operation_id: crypto.randomUUID() },
  ])
  const workout = active.workouts[workoutId]
  workout.intervals = [{ id: 19, start: startTime, end: null }]
  workout.activity = 19
  let server = { ...active, current: 19 }
  let online = true
  const actions: string[] = []
  vi.mocked(fetchJson).mockImplementation(async (_path, init) => {
    if (!online) throw new Error('Offline')
    if (init?.method === 'POST') {
      const write: Sent = JSON.parse(String(init.body))
      actions.push(write.action)
      server = { ...preview(server, [write]), current: 19, revision: server.revision + 1 }
      const saved = server.workouts[workoutId]
      if (write.action === 'log') {
        if (action === 'remove') saved.exercises[0].sets[0].reps = 11
        else {
          saved.activity = 29
          saved.intervals[0].id = 29
          server.current = 29
        }
      }
    }
    return structuredClone(server)
  })
  const store = new WorkoutStore('example:real-conflict', () => {})
  await store.refresh()
  online = false
  await store.submit({ action: 'log', workout: workoutId, exercise: 'bench', sets: [entry] }, startTime)
  const id = await store.submit(action === 'remove'
    ? { action, workout: workoutId, exercise: 'bench' }
    : { action, workout: workoutId, delete_time: true }, finishTime)
  await vi.waitFor(() => expect(store.getState().error).toBe('Offline'))

  online = true
  await store.refresh()
  expect(actions).toEqual(['log'])
  expect(store.getState().conflict?.id).toBe(id)
  const saved = store.getServerSnapshot()?.workouts[workoutId]
  if (action === 'remove') expect(saved?.exercises[0].sets[0].reps).toBe(11)
  else expect(saved?.intervals[0].id).toBe(29)
})
