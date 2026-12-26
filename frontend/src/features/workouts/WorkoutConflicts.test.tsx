import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'
import { ApiHttpError, fetchJson } from '../../lib/api/client'
import { WorkoutSyncStatus } from './WorkoutControls'
import { WorkoutSession } from './WorkoutSession'
import { WorkoutPluginSettings } from './WorkoutSettings'
import { measure, preview, type Command, type Snapshot, type WorkoutSet, type Write } from './workoutModel'
import { WorkoutStore } from './workoutStore'
import { useWorkouts, WorkoutContext } from './useWorkouts'

vi.mock('../../lib/api/client', async original => ({ ...await original<typeof import('../../lib/api/client')>(), fetchJson: vi.fn() }))

const start = '2026-10-15T09:00:00Z'
const end = '2026-10-15T10:00:00Z'
const set: WorkoutSet = {
  id: 'first', weight: '55', unit: 'kg', reps: 8, seconds: null, left_reps: null, right_reps: null,
  kind: 'working', notes: '', done: true, completed: start,
}
const newer: WorkoutSet = { ...set, id: 'second', reps: 6, notes: 'Newer set' }
let server: Snapshot
let online: boolean
let sent: (Write & { revision: number })[]
let store: WorkoutStore

function elsewhere(command: Command) {
  server = { ...preview(server, [{ ...command, at: end, operation_id: crypto.randomUUID() }]), revision: server.revision + 1 }
}
const edit = (changes: Partial<WorkoutSet>): Command => {
  const { id, completed, ...entry } = { ...set, ...changes }
  void completed
  return { action: 'edit', workout: 'push', exercise: 'bench', set_id: id, sets: [entry] }
}
const addSet: Command = { action: 'log', workout: 'push', exercise: 'bench', sets: [newer] }
const bench = () => server.workouts.push?.exercises[0]

function Planner() {
  const { snapshot } = useWorkouts()
  const workout = snapshot?.workouts.push
  const none = () => {}
  return <><WorkoutSyncStatus />
    {snapshot && workout && <WorkoutSession snapshot={snapshot} workout={workout} close={none} pin={none} start={none} compare={none} openExercise={none} />}
  </>
}

beforeEach(async () => {
  localStorage.clear()
  vi.resetAllMocks()
  online = true
  sent = []
  server = {
    revision: 1, enabled: true, timezone: 'UTC', current: null, habits: [], plans: [], types: [{ id: 7, name: 'exercise/gym' }],
    settings: { task_type_ids: [7], unit: 'kg', names: ['Push'], rest_seconds: 90, auto_rest: false,
      rest_overrides: {}, increment: 2.5, habit_id: null, habit_minutes: 20, habit_time_only: true },
    library: { bench: { name: 'Barbell bench press', equipment: 'Barbell', muscle: 'Chest', mode: 'total', aliases: [] } },
    workouts: { push: {
      id: 'push', name: 'Bench practice', notes: '', partial: false, status: 'finished', start, end, activity: 19,
      activity_name: 'Bench practice', task_type_id: 7, intervals: [{ id: 19, start, end }], duration_seconds: 3600, resumable: false,
      exercises: [{ id: 'bench', notes: '', sets: [set], records: [], metrics: measure([set], 'total', 'kg') }],
    } },
  }
  vi.mocked(fetchJson).mockImplementation(async (_path, init) => {
    if (!online) throw new Error('Offline')
    if (init?.method === 'POST') {
      const write: Write & { revision: number } = JSON.parse(String(init.body))
      sent.push(write)
      if (write.revision !== server.revision) throw new ApiHttpError(409, 'Workout changed.')
      server = { ...preview(server, [write]), revision: server.revision + 1 }
    }
    return structuredClone(server)
  })
  store = new WorkoutStore('example:review', () => {})
  await store.refresh()
})

function open(page = <Planner />) {
  render(<MemoryRouter><WorkoutContext.Provider value={{ store, rest: null, setRest: () => {},
    alerts: { sound: false, vibration: false }, setAlerts: () => {} }}>{page}</WorkoutContext.Provider></MemoryRouter>)
  return userEvent.setup()
}
type User = ReturnType<typeof open>
const click = (user: User, name: string) => user.click(screen.getByRole('button', { name }))
async function openRemoval(user: User) {
  await click(user, 'Barbell bench press')
  await click(user, 'Actions for Barbell bench press')
  await click(user, 'Remove exercise')
}
async function openDiscard(user: User) {
  await click(user, 'Workout actions')
  await click(user, 'Discard workout')
}
async function review(user: User) {
  await user.click(await screen.findByRole('button', { name: 'Review pending change' }))
  return screen.getByRole('dialog', { name: 'Review pending change' })
}
const synced = () => waitFor(() => expect(store.getState().pending).toHaveLength(0))

test.each([
  ['Discard and delete time', /permanently delete its recorded time/, true],
  ['Discard and keep time', /recorded time will stay/, false],
] as const)('the review of an offline %s names the date, the time choice and newer work', async (choice, consequence, deleteTime) => {
  const user = open()
  online = false
  await openDiscard(user)
  await click(user, choice)
  elsewhere(addSet)
  elsewhere({ action: 'update', workout: 'push', notes: 'Shoulder felt fine' })
  online = true
  await store.refresh()

  const dialog = await review(user)
  expect(dialog).toHaveTextContent(consequence)
  expect(dialog).toHaveTextContent('Bench practice')
  expect(dialog).toHaveTextContent(/Oct 15, 2026/)
  expect(dialog).toHaveTextContent(/1:00:00/)
  expect(dialog).toHaveTextContent('Shoulder felt fine')
  expect(within(dialog).getByText(/55 kg × 6 reps/).closest('li')).toHaveTextContent(/New.*Newer set/)
  expect(within(dialog).getByText(/55 kg × 8 reps/).closest('li')).not.toHaveTextContent('New')
  expect(server.workouts.push).toBeDefined()
  await user.click(within(dialog).getByRole('button', { name: 'Retry change' }))
  await synced()
  expect(sent.at(-1)).toMatchObject({ action: 'discard', delete_time: deleteTime })
  expect(server.workouts.push).toBeUndefined()
})

test.each([
  ['completion', { done: false }, 'Completed', ['No', 'Yes']],
  ['a newer note', { notes: 'Use lighter weights next time' }, 'Set notes', ['Use lighter weights next time', 'Long pause between reps']],
  ['the set type', { kind: 'drop' }, 'Set type', ['drop', 'working']],
] as const)('a set conflict shows %s on both sides before Retry overwrites it', async (_name, changes, field, values) => {
  const user = open()
  await click(user, 'Edit set 1')
  await user.type(screen.getByLabelText('Set notes'), 'Long pause between reps')
  elsewhere(edit(changes))
  await click(user, 'Save set')

  const dialog = await review(user)
  const row = within(dialog).getByRole('row', { name: new RegExp('^' + field) })
  expect(within(row).getAllByRole('cell').map(cell => cell.textContent)).toEqual(values)
  expect(within(dialog).getByText(/^Retry will overwrite/)).toHaveTextContent(field)
  expect(bench()!.sets[0]).toMatchObject(changes)
  await user.click(within(dialog).getByRole('button', { name: 'Discard pending change' }))
  await synced()
  expect(bench()!.sets[0]).toMatchObject(changes)
  expect(sent).toHaveLength(0)
})

test.each([
  ['Remove exercise', openRemoval, 'Remove exercise'],
  ['Discard workout', openDiscard, 'Discard and keep time'],
] as const)('%s keeps work that arrived while its confirmation was open', async (_name, confirmation, confirm) => {
  const user = open()
  await confirmation(user)
  expect(screen.getByRole('dialog')).toHaveTextContent(/55 kg × 8 reps/)
  elsewhere(edit({ notes: 'Use lighter weights next time' }))
  elsewhere(addSet)
  await store.refresh()
  await click(user, confirm)

  const dialog = await review(user)
  expect(sent).toHaveLength(0)
  expect(within(dialog).getByText(/Use lighter weights next time/).closest('li')).toHaveTextContent(/Changed/)
  expect(within(dialog).getByText(/Newer set/).closest('li')).toHaveTextContent(/New/)
  await user.click(within(dialog).getByRole('button', { name: 'Discard pending change' }))
  await synced()
  expect(bench()!.sets).toHaveLength(2)
})

test.each([
  ['Remove exercise', openRemoval, 'Remove exercise'],
  ['Discard workout', openDiscard, 'Discard and keep time'],
] as const)('%s still applies directly after an unrelated background change', async (_name, confirmation, confirm) => {
  const user = open()
  await confirmation(user)
  elsewhere({ action: 'configure', settings: { increment: 5 } })
  await store.refresh()
  await click(user, confirm)
  await synced()
  expect(sent).toHaveLength(1)
  expect(bench()).toBeUndefined()
})

test('Retry applies only to the version on screen and requires another review of later work', async () => {
  const user = open()
  await openRemoval(user)
  elsewhere(edit({ notes: 'First note' }))
  await click(user, 'Remove exercise')
  const dialog = await review(user)
  expect(dialog).toHaveTextContent('First note')

  // This version exists on the server but has not reached the open review.
  elsewhere(addSet)
  await user.click(within(dialog).getByRole('button', { name: 'Retry change' }))
  const second = await review(user)
  expect(sent).toHaveLength(0)
  expect(within(second).getByText(/Newer set/).closest('li')).toHaveTextContent(/New/)

  // A background refresh under the open review must not swap in work without saying so.
  elsewhere({ action: 'update', workout: 'push', exercise: 'bench', notes: 'Warm up longer' })
  await store.refresh()
  expect(await within(second).findByRole('alert')).toHaveTextContent(/changed while you were reviewing/)
  expect(second).not.toHaveTextContent('Warm up longer')
  await user.click(within(second).getByRole('button', { name: 'Show latest version' }))
  expect(second).toHaveTextContent('Warm up longer')
  await user.click(within(second).getByRole('button', { name: 'Retry change' }))
  await synced()
  expect(sent).toHaveLength(1)
  expect(bench()).toBeUndefined()
})

test('a set held while Workouts is disabled is not reported as removed', async () => {
  const user = open()
  await click(user, 'Edit set 1')
  await user.type(screen.getByLabelText('Set notes'), 'Steady')
  const enabled = server
  server = { ...server, enabled: false, workouts: {}, library: {}, revision: 2 }
  await click(user, 'Save set')
  const dialog = await review(user)
  expect(dialog).toHaveTextContent('Enable Workouts to see the latest saved version.')
  expect(dialog).not.toHaveTextContent('removed')
  expect(within(dialog).getByRole('button', { name: 'Retry change' })).toBeDisabled()

  server = { ...enabled, revision: 3 }
  await store.refresh()
  await user.click(await within(dialog).findByRole('button', { name: 'Show latest version' }))
  expect(within(dialog).getByRole('row', { name: /^Set notes None Steady/ })).toBeVisible()
  await user.click(within(dialog).getByRole('button', { name: 'Retry change' }))
  await synced()
  expect(bench()!.sets[0].notes).toBe('Steady')
})

test.each([
  ['Workout shortcuts', /^Workout shortcuts \(/, 'Bench,Run', { names: ['Rows', 'Legs'] }, ['Rows, Legs', 'Bench, Run'], { names: ['Bench', 'Run'] }],
  ['Rest (seconds)', /^Rest \(seconds\)$/, '125', { rest_seconds: 80 }, ['80', '125'], { rest_seconds: 125 }],
] as const)('a settings conflict in %s shows the saved and pending values before Retry', async (label, input, text, newer, values, pending) => {
  const user = open(<WorkoutPluginSettings />)
  await click(user, 'Configure')
  const field = screen.getByLabelText(input)
  await user.clear(field)
  await user.type(field, text)
  elsewhere({ action: 'configure', settings: { ...newer, names: 'names' in newer ? [...newer.names] : ['Push'], unit: 'lb' } })
  await store.refresh()
  await click(user, 'Save settings')

  await screen.findByRole('button', { name: 'Review pending change' })
  expect(sent).toHaveLength(0)
  await click(user, 'Configure')
  const note = screen.getByRole('note')
  expect(note).toHaveTextContent('change waiting for review')
  expect(note).toHaveTextContent(label + ': ' + values[0])
  await click(user, 'Cancel')

  const dialog = await review(user)
  const row = within(dialog).getByRole('row', { name: new RegExp('^' + label.replace(/[()]/g, '\\$&')) })
  expect(within(row).getAllByRole('cell').map(cell => cell.textContent)).toEqual(values)
  expect(within(dialog).getAllByRole('row')).toHaveLength(2)
  expect(server.settings).toMatchObject(newer)
  await user.click(within(dialog).getByRole('button', { name: 'Retry change' }))
  await synced()
  expect(server.settings).toMatchObject({ ...pending, unit: 'lb' })
})

test('enabling keeps a weight unit that another device chose while the form was open', async () => {
  server = { ...server, enabled: false, revision: 2 }
  await store.refresh()
  const user = open(<WorkoutPluginSettings />)
  await click(user, 'Enable')
  elsewhere({ action: 'configure', settings: { unit: 'lb' } })
  await store.refresh()
  await click(user, 'Enable Workouts')
  await synced()
  expect(sent.at(-1)).toMatchObject({ action: 'configure', settings: { enabled: true, task_type_ids: [7] } })
  expect(server.settings.unit).toBe('lb')
})

test('retrying a reviewed deletion orders it after the Day correction', async () => {
  online = false
  await store.submit({ action: 'discard', workout: 'push', delete_time: true }, end)
  await vi.waitFor(() => expect(store.getState().error).toBe('Offline'))
  server.workouts.push.intervals[0].end = '2026-10-15T10:30:00Z'
  server.workouts.push.duration_seconds = 5400
  online = true
  await store.refresh()
  const held = store.getState().conflict!
  expect(sent).toHaveLength(0)
  const reviewedAt = Date.now()
  await store.review(true, { id: held.id, snapshot: store.getServerSnapshot()! })
  await vi.waitFor(() => expect(sent).toHaveLength(1))
  expect(Date.parse(sent[0].at)).toBeGreaterThanOrEqual(reviewedAt)
  expect(sent[0]).toMatchObject({ action: 'discard', delete_time: true, operation_id: held.id })
})

test('reconnect distinguishes same-name recordings by start time in the reporting zone', async () => {
  server.timezone = 'Asia/Singapore'
  for (const [id, hour] of [[51, '00'], [52, '09']] as const) {
    const from = `2026-10-15T${hour}:00:00Z`, to = `2026-10-15T${hour}:30:00Z`
    server.workouts[String(id)] = {
      ...server.workouts.push, id: String(id), activity: id, name: 'Gym session', exercises: [],
      start: from, end: to, intervals: [{ id, start: from, end: to }],
    }
  }
  server.workouts.push.status = 'detached'
  server.workouts.push.intervals = []
  await store.refresh()
  const user = open()
  await click(user, 'Reconnect recorded time')
  const options = screen.getAllByRole('option', { name: /Gym session/ })
  expect(options).toHaveLength(2)
  expect(options.find(o => o.getAttribute('value') === '51')).toHaveTextContent(/8:00/)
  expect(options.find(o => o.getAttribute('value') === '52')).toHaveTextContent(/5:00 PM|17:00/)
  await user.selectOptions(screen.getByRole('combobox'), '52')
  await click(user, 'Attach to workout')
  await waitFor(() => expect(sent[0]).toMatchObject({ action: 'relink', attach: 52 }))
})
