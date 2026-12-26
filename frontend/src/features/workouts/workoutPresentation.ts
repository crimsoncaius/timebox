import { calendarIsoDateInTimeZone } from '../../lib/time'
import { convertLoad, recordedWork, sameSet, setLabel, workoutsByDate,
  type Exercise, type SetInput, type Settings, type Snapshot, type Workout, type WorkoutSet, type Write,
} from './workoutModel'

export const dateKey = (at: string, snapshot: Snapshot) => calendarIsoDateInTimeZone(new Date(at), snapshot.timezone)
export const dayOffset = (iso: string, days: number) => new Date(Date.parse(iso) + days * 86400000).toISOString().slice(0, 10)
export const weekOf = (iso: string) => dayOffset(iso, -((new Date(iso).getUTCDay() + 6) % 7))
export const recordDate = (at: string, timeZone: string) =>
  new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short', timeZone }).format(new Date(at))

export function completedSets(workout: Workout) {
  return workout.exercises.reduce((sum, lift) => sum + lift.sets.filter(set => set.done).length, 0)
}

export function canRepeat(workout: Workout) {
  return workout.status !== 'active' && workout.exercises.some(lift => lift.metrics.count > 0)
}

export function quickRepeats(recent: Workout[]) {
  const byName = new Map<string, Workout>()
  for (const workout of recent) {
    const key = workout.name.trim().toLowerCase()
    if (canRepeat(workout) && !byName.has(key)) byName.set(key, workout)
    if (byName.size === 3) break
  }
  return [...byName.values()]
}

export function workoutVolume(workout: Workout) {
  let total: number | null = null
  for (const { metrics } of workout.exercises) {
    if (metrics.volume != null) total = (total ?? 0) + metrics.volume
  }
  return total
}

export function topSet(sets: WorkoutSet[], mode: Exercise['mode']) {
  const reps = (s: WorkoutSet) => mode !== 'unilateral' ? s.reps ?? 0
    : s.reps != null ? s.reps * 2 : (s.left_reps ?? 0) + (s.right_reps ?? 0)
  const load = (s: WorkoutSet) => {
    if (mode === 'seconds') return s.seconds ?? 0
    if (mode === 'bodyweight') return 0
    if (s.weight == null) return -Infinity
    return convertLoad(Number(s.weight), s.unit, 'kg') * (mode === 'assisted' ? -1 : 1)
  }
  return sets.filter(recordedWork).reduce<WorkoutSet | undefined>((best, set) =>
    !best || load(set) > load(best) || (load(set) === load(best) && reps(set) > reps(best)) ? set : best, undefined)
}

export function exerciseUsage(snapshot: Snapshot) {
  const usage = new Map<string, { latest: string; sessions: number }>()
  for (const workout of workoutsByDate(snapshot)) {
    if (workout.status === 'active') continue
    for (const lift of workout.exercises) {
      if (!lift.metrics.count) continue
      const entry = usage.get(lift.id)
      if (entry) entry.sessions++
      else usage.set(lift.id, { latest: workout.start, sessions: 1 })
    }
  }
  return usage
}

export function progressMetrics(mode: Exercise['mode']) {
  const basic = ['reps', 'count', 'frequency'] as const
  switch (mode) {
    case 'seconds': return ['seconds', 'count', 'frequency'] as const
    case 'bodyweight': return basic
    case 'assisted': return ['atWeight', ...basic] as const
    case 'added': return ['max', 'atWeight', ...basic] as const
    default: return ['max', 'one_rm', 'atWeight', 'volume', ...basic] as const
  }
}

const yesNo = (value: boolean) => value ? 'Yes' : 'No'
const listed = (values: string[]) => values.join(', ') || 'None'

function measurements(set: SetInput, exercise?: Exercise) {
  const normalized = { ...set, weight: set.weight == null ? null : String(Number(set.weight)) }
  return setLabel(normalized, exercise ?? { name: '', mode: 'total', equipment: '', muscle: '', aliases: [] })
}

export function setDetails(set: SetInput, exercise?: Exercise) {
  return [measurements(set, exercise), set.kind, set.done ? 'Completed' : 'Not completed', set.notes.trim() && 'Notes: ' + set.notes.trim()]
    .filter(Boolean).join(' · ')
}

export function setChange(set: WorkoutSet, before?: WorkoutSet) {
  if (!before) return 'New'
  return sameSet(set, before) ? null : 'Changed'
}

type Comparison = { label: string; latest: string; pending: string }

const settingLabels: Record<keyof Settings, string> = {
  task_type_ids: 'Linked Task Types', unit: 'Weight unit', names: 'Workout shortcuts', rest_seconds: 'Rest (seconds)',
  auto_rest: 'Start rest after a set', rest_overrides: 'Exercise rest overrides', increment: 'Weight increment',
  habit_id: 'Habit', habit_minutes: 'Minimum workout minutes', habit_time_only: 'Count workouts without sets',
}

function settingValue(key: keyof Settings, settings: Partial<Settings>, snapshot: Snapshot) {
  const named = (items: { id: number; name: string }[], id: number) => items.find(item => item.id === id)?.name ?? '#' + id
  if (key === 'task_type_ids') return listed((settings.task_type_ids ?? []).map(id => named(snapshot.types, id)))
  if (key === 'names') return listed(settings.names ?? [])
  if (key === 'rest_overrides') {
    return listed(Object.entries(settings.rest_overrides ?? {}).sort(([a], [b]) => a.localeCompare(b))
      .map(([id, seconds]) => (snapshot.library[id]?.name ?? id) + ' ' + seconds + ' s'))
  }
  if (key === 'habit_id') return settings.habit_id == null ? 'No Habit' : named(snapshot.habits, settings.habit_id)
  const value = settings[key]
  return typeof value === 'boolean' ? yesNo(value) : String(value)
}

/** Every field a pending change replaces, beside the latest saved value. */
export function reviewComparison(write: Write, snapshot: Snapshot): Comparison[] {
  // A disabled snapshot omits workouts, so it cannot show whether an entry still exists.
  if (!snapshot.enabled && write.action !== 'configure') return []
  const workout = 'workout' in write ? snapshot.workouts[write.workout] : undefined
  const exerciseId = 'exercise' in write ? write.exercise : undefined
  const index = workout?.exercises.findIndex(item => item.id === exerciseId) ?? -1
  const lift = workout?.exercises[index]
  if (write.action === 'edit' || write.action === 'delete') {
    const saved = lift?.sets.find(set => set.id === write.set_id)
    const pending = write.action === 'edit' ? write.sets[0] : undefined
    const exercise = exerciseId ? snapshot.library[exerciseId] : undefined
    const row = (label: string, value: (set: SetInput) => string): Comparison => ({
      label, latest: saved ? value(saved) : 'Set removed', pending: pending ? value(pending) : 'Delete set',
    })
    return [row('Set', set => measurements(set, exercise)), row('Set type', set => set.kind),
      row('Completed', set => yesNo(set.done)), row('Set notes', set => set.notes.trim() || 'None')]
  }
  if (write.action === 'update') {
    const target = write.exercise ? lift : workout
    if (!target) return []
    return [
      ...(write.name === undefined ? [] : [{ label: 'Workout name', latest: workout!.name, pending: write.name }]),
      ...(write.notes === undefined ? [] : [{ label: write.exercise ? 'Exercise notes' : 'Workout notes',
        latest: target.notes.trim() || 'None', pending: write.notes.trim() || 'None' }]),
      ...(write.partial === undefined ? [] : [{ label: 'Partial workout', latest: yesNo(workout!.partial), pending: yesNo(write.partial) }]),
    ]
  }
  if (write.action === 'move' && lift) return [{ label: 'Position', latest: String(index + 1), pending: String(write.position + 1) }]
  if (write.action === 'configure') {
    const { enabled, create_type, ...settings } = write.settings
    return [
      ...(enabled === undefined ? [] : [{ label: 'Workouts enabled', latest: yesNo(snapshot.enabled), pending: yesNo(enabled) }]),
      ...(create_type ? [{ label: 'Task Type', latest: settingValue('task_type_ids', snapshot.settings, snapshot), pending: create_type }] : []),
      ...(Object.keys(settings) as (keyof Settings)[]).map(key => ({
        label: settingLabels[key], latest: settingValue(key, snapshot.settings, snapshot), pending: settingValue(key, settings, snapshot),
      })),
    ]
  }
  return []
}

export function reviewEffect(write: Write, snapshot: Snapshot) {
  const exercise = (id: string) => snapshot.library[id]?.name ?? id
  switch (write.action) {
    case 'discard': return write.delete_time
      ? 'Discard and delete time. Retrying will delete this workout and permanently delete its recorded time.'
      : 'Discard and keep time. Retrying will delete this workout. Its recorded time will stay in Day.'
    case 'remove': return 'Retrying will remove ' + exercise(write.exercise) + ' with all its sets and notes from this workout.'
    case 'delete': return 'Retrying will delete this set.'
    case 'start': return (snapshot.current == null ? 'Retrying will start ' : 'Retrying will switch the Current Activity to ') + write.name + '.'
    case 'historical': return 'Retrying will log ' + write.name + ', ' + recordDate(write.start, snapshot.timezone) + ' – ' + recordDate(write.end, snapshot.timezone) + '.'
    case 'finish': return 'Retrying will finish this workout.'
    case 'log': return 'Retrying will add ' + write.sets.map(set => setDetails(set, snapshot.library[write.exercise])).join('; ') + '.'
    case 'add': return 'Retrying will add ' + listed(write.exercises.map(exercise)) + '.'
    case 'create': return 'Retrying will create the exercise ' + write.custom.name + '.'
    case 'merge': {
      const other = snapshot.workouts[write.other]
      return 'Retrying will merge this workout with ' + (other ? other.name + ', ' + recordDate(other.start, snapshot.timezone) : 'another workout') + '.'
    }
    case 'relink': return write.restore_type ? 'Retrying will restore the linked Task Type.' : 'Retrying will attach the chosen recorded time to this workout.'
    default: return 'Retrying will replace the latest saved values with your change.'
  }
}
