import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { WorkoutsPage } from './WorkoutsPage'
import { activeWorkout, measure, previousWork, type Snapshot, type Workout, type WorkoutSet } from './workoutModel'
import { progressMetrics, topSet, workoutVolume } from './workoutPresentation'
import type { WorkoutStore } from './workoutStore'

vi.mock('../../components/Layout', () => ({ Layout: ({ children }: { children: ReactNode }) => <main>{children}</main> }))
vi.mock('./useWorkouts', () => ({
  useWorkoutClock: () => Date.now(),
  useWorkouts: () => ({ snapshot, active: activeWorkout(snapshot), context: { store: { submit } } }),
}))

let snapshot: Snapshot
const submit = vi.fn<WorkoutStore['submit']>()
const set: WorkoutSet = {
  id: '1', done: true, kind: 'working', weight: '70', unit: 'kg', reps: 9,
  left_reps: null, right_reps: null, seconds: null, notes: '', completed: null,
}
function session(id: string, start: string, sets: WorkoutSet[]): Workout {
  return {
    id, start, name: 'Push', status: 'finished', notes: '', activity_name: null, activity: null, task_type_id: 7,
    end: new Date(Date.parse(start) + 1800000).toISOString(), duration_seconds: 1800, partial: false, resumable: false, intervals: [],
    exercises: [{ id: 'bench', notes: '', sets, records: [], metrics: measure(sets, 'total', 'kg') }],
  }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-25T10:00:00Z'))
  snapshot = {
    revision: 1, enabled: true, timezone: 'Asia/Singapore', current: null, habits: [], plans: [], types: [],
    settings: { task_type_ids: [7], unit: 'kg', names: ['Push'], rest_seconds: 90, auto_rest: false,
      rest_overrides: {}, increment: 2.5, habit_id: null, habit_minutes: 20, habit_time_only: true },
    library: {
      bench: { name: 'Barbell bench press', muscle: 'Chest', equipment: 'Barbell', mode: 'total', aliases: ['flat bench'] },
      plank: { name: 'Plank', muscle: 'Core', equipment: 'Mat', mode: 'seconds', aliases: [] },
    },
    workouts: {
      morning: session('morning', '2026-12-22T23:00:00Z', [set, { ...set, id: '2', kind: 'warm-up' }, { ...set, id: '3', done: false }]),
      evening: session('evening', '2026-12-23T10:00:00Z', []),
    },
  }
})
afterEach(() => {
  vi.useRealTimers()
  submit.mockReset()
  localStorage.clear()
})

function browse(path = '/workouts') {
  render(<MemoryRouter initialEntries={[path]}><WorkoutsPage /></MemoryRouter>)
  return userEvent.setup()
}

function delaySetSave() {
  let finish!: (id: string) => void
  submit.mockReturnValueOnce(new Promise<string>(resolve => { finish = resolve }))
  return () => act(async () => { finish('first') })
}

test('a delayed confirmation preserves the next set and its notes across reopening the workout', async () => {
  snapshot.workouts = { now: { ...session('now', '2026-12-25T09:00:00Z', []), status: 'active' } }
  const finishSave = delaySetSave()
  submit.mockResolvedValueOnce('second')
  const user = browse()
  const reps = screen.getByLabelText('Reps')
  const confirm = screen.getByRole('button', { name: 'Confirm set' })
  await user.type(screen.getByLabelText('Weight'), '70')
  await user.type(reps, '10')
  await user.click(confirm)
  expect(confirm).toBeDisabled()
  await user.clear(reps)
  await user.type(reps, '9')
  await user.click(screen.getByRole('button', { name: 'Increase weight' }))
  await user.selectOptions(screen.getByLabelText('Set unit'), 'lb')
  await user.click(screen.getByRole('button', { name: 'Type and notes' }))
  await user.selectOptions(screen.getByLabelText('Set type'), 'drop')
  await user.type(screen.getByLabelText('Set notes'), 'Slow descent')
  await finishSave()

  expect(confirm).toBeEnabled()
  expect(reps).toHaveValue(9)
  expect(screen.getByLabelText('Set notes')).toHaveValue('Slow descent')
  await user.click(screen.getByRole('button', { name: 'Back to workouts' }))
  await user.click(screen.getByRole('button', { name: /Open Push/ }))
  await user.click(screen.getByRole('button', { name: 'Confirm set' }))
  expect(submit.mock.calls.map(([command]) => command)).toMatchObject([
    { action: 'log', sets: [{ weight: '70', unit: 'kg', reps: 10, kind: 'working', notes: '' }] },
    { action: 'log', sets: [{ weight: '72.5', unit: 'lb', reps: 9, kind: 'drop', notes: 'Slow descent' }] },
  ])
  expect(localStorage.getItem('workouts:draft:now:bench')).toBeNull()
})

test('a save from a closed editor leaves a newer draft copied from Previous in storage', async () => {
  snapshot.workouts.now = { ...session('now', '2026-12-25T09:00:00Z', [{ ...set, reps: 10 }]), status: 'active' }
  const finishSave = delaySetSave()
  const user = browse()
  await user.click(screen.getByRole('button', { name: 'Increase weight' }))
  await user.click(screen.getByRole('button', { name: 'Confirm set' }))
  await user.click(screen.getByRole('button', { name: 'Back to workouts' }))
  await user.click(screen.getByRole('button', { name: /Open Push/ }))
  await user.click(screen.getByRole('button', { name: /Copy previous set 1/ }))
  await finishSave()
  expect(JSON.parse(localStorage.getItem('workouts:draft:now:bench')!)).toMatchObject({ weight: '70', reps: 9 })
})

test('the week opens all sessions on a reporting day and includes completed warm-ups in the summary', async () => {
  const user = browse()
  expect(screen.getByText('Sets').parentElement).toHaveTextContent('2')
  await user.click(screen.getByRole('button', { name: /Wednesday.*2 workouts/ }))
  expect(screen.getByRole('tab', { name: 'History' })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getAllByRole('button', { name: /Push/ })).toHaveLength(2)
  expect(screen.getByRole('button', { name: /Push.*7:00.*2 sets/ })).toBeVisible()
  expect(screen.getByRole('button', { name: /Push.*6:00.*0 sets/ })).toBeVisible()
  expect(screen.getByText('1 ×', { exact: false }).parentElement).toHaveTextContent('Barbell bench press')
  expect(screen.getByText('70 kg × 9')).toBeVisible()
  expect(screen.getByText('630 kg volume')).toBeVisible()
  expect(screen.getAllByText('Top set')).toHaveLength(1)
  await user.click(screen.getByRole('button', { name: 'Show all' }))
  expect(screen.getByRole('heading', { name: 'All workouts (2)' })).toBeVisible()
})

test('selecting an empty past day prefills that date and history omits weeks outside the month', async () => {
  const user = browse()
  await user.click(screen.getByRole('button', { name: /Thursday.*0 workouts/ }))
  const calendar = screen.getByRole('region', { name: 'Workout calendar' })
  expect(within(calendar).getAllByRole('button', { name: /workout/ })).toHaveLength(31)
  expect(screen.getByText('No workouts recorded on this day.')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Log past workout' }))
  expect(screen.getByLabelText('Start date')).toHaveValue('2026-12-24')
  expect(screen.getByLabelText('End date')).toHaveValue('2026-12-24')
  expect(screen.getByLabelText('Start time')).toHaveValue('09:00')
  expect(screen.getByLabelText('End time')).toHaveValue('10:00')
})

test('the library keeps search on return and omits unlogged repeats and live sessions from progress', async () => {
  snapshot.workouts.now = { ...session('now', '2026-12-25T09:00:00Z', [set]), status: 'active' }
  const user = browse('/workouts?view=history')
  await user.click(screen.getByRole('tab', { name: 'History' }))
  await user.keyboard('{ArrowRight}')
  expect(screen.getByRole('tab', { name: 'Exercises' })).toHaveFocus()
  await user.type(screen.getByRole('searchbox'), 'flat bench')
  expect(screen.getByRole('button', { name: /Barbell bench press.*Last used/ })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Frequent' }))
  await user.click(screen.getByRole('button', { name: /Barbell bench press.*1 session/ }))
  await user.click(screen.getByRole('button', { name: 'Frequency' }))
  expect(screen.getByText('1 workout')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Back to exercises' }))
  expect(screen.getByRole('searchbox')).toHaveValue('flat bench')
  await user.click(screen.getByRole('button', { name: 'Filters' }))
  await user.selectOptions(screen.getByLabelText('Muscle'), 'Core')
  expect(screen.getByText('No matching exercises.')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Show all exercises' }))
  expect(screen.getByRole('button', { name: /Plank/ })).toBeVisible()
})

test('repeat offers sessions with recorded working sets and skips empty and warm-up-only sessions', async () => {
  snapshot.workouts.warmup = session('warmup', '2026-12-24T09:00:00Z', [{ ...set, kind: 'warm-up' }])
  const user = browse()
  await user.click(screen.getByRole('button', { name: 'Start workout' }))
  const choices = within(screen.getByRole('combobox', { name: 'Repeat previous exercises' }))
  expect(choices.getAllByRole('option').map(option => option.getAttribute('value'))).toEqual(['', 'morning'])
})

test('quick repeat uses the newest eligible session for each name and requires confirmation', async () => {
  snapshot.workouts.latest = { ...session('latest', '2026-12-24T10:00:00Z', [set]), name: 'PUSH' }
  snapshot.workouts.rest = session('rest', '2026-12-25T01:00:00Z', [])
  const user = browse()
  const repeats = within(screen.getByRole('region', { name: 'Quick repeat' }))
  expect(repeats.getAllByRole('button')).toHaveLength(1)
  await user.click(repeats.getByRole('button', { name: /Repeat PUSH/ }))
  expect(screen.getByRole('combobox', { name: 'Repeat previous exercises' })).toHaveValue('latest')
  expect(screen.getByLabelText('Workout name')).toHaveValue('PUSH')
})

test('top sets respect units, effort, assistance, elapsed seconds and both sides', () => {
  const light: WorkoutSet = { ...set, weight: '150', unit: 'lb' }
  const heavier: WorkoutSet = { ...set, weight: '80' }
  expect(topSet([light, set, { ...heavier, done: false }, { ...heavier, kind: 'warm-up' }], 'total')).toBe(set)
  expect(topSet([light, set], 'assisted')).toBe(light)
  expect(topSet([set, { ...set, reps: 13 }], 'bodyweight')?.reps).toBe(13)
  expect(topSet([{ ...set, seconds: 30 }, { ...set, seconds: 40 }], 'seconds')?.seconds).toBe(40)
  expect(topSet([set, { ...set, reps: null, left_reps: 10, right_reps: 6 }], 'unilateral')).toBe(set)
  expect(workoutVolume(snapshot.workouts.evening)).toBeNull()
})

test('previous values skip unfinished rows, warm-up-only and same-time sessions', () => {
  snapshot.workouts.recent = session('recent', '2026-12-24T00:00:00Z', [{ ...set, kind: 'warm-up' }])
  snapshot.workouts.current = session('current', '2026-12-25T00:00:00Z', [set])
  snapshot.workouts.other = session('other', snapshot.workouts.current.start, [{ ...set, reps: 33 }])
  expect(previousWork(snapshot, snapshot.workouts.current, 'bench')).toEqual([set])
})

test('progress compares adjacent points within the chosen period, including negative changes', async () => {
  snapshot.workouts.earlier = session('earlier', '2026-11-03T00:00:00Z', [{ ...set, reps: 10 }])
  const user = browse('/workouts?view=exercises&exercise=bench')
  expect(screen.getByText('No change')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Volume' }))
  expect(screen.getByText('-70 kg vs previous')).toBeVisible()
  await user.click(screen.getByRole('button', { name: '1M' }))
  expect(screen.queryByText(/vs previous/)).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '1M', pressed: true })).toBeVisible()
})

test('chart choices only contain measures supported by the exercise', () => {
  expect(progressMetrics('seconds')).toEqual(['seconds', 'count', 'frequency'])
  expect(progressMetrics('bodyweight')).toEqual(['reps', 'count', 'frequency'])
  expect(progressMetrics('assisted')).toEqual(['atWeight', 'reps', 'count', 'frequency'])
  expect(progressMetrics('added')).not.toContain('volume')
  expect(progressMetrics('total')).toContain('one_rm')
})
