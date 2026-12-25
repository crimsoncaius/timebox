export type Unit = 'kg' | 'lb'
export const modes = ['total', 'per hand', 'added', 'assisted', 'bodyweight', 'seconds', 'unilateral'] as const
export const kinds = ['working', 'warm-up', 'drop', 'failure'] as const
export type Exercise = { name: string; mode: typeof modes[number]; equipment: string; muscle: string; aliases: string[] }
export type SetInput = {
  weight: string | null; unit: Unit; reps: number | null; seconds: number | null
  left_reps: number | null; right_reps: number | null
  kind: typeof kinds[number]; notes: string; done: boolean
}
export type WorkoutSet = SetInput & { id: string; completed: string | null }
export type Metrics = {
  count: number; reps: number; seconds: number; max: number | null; volume: number | null
  best: Record<string, number>; one_rm: number | null
}
export type WorkoutExercise = { id: string; notes: string; sets: WorkoutSet[]; metrics: Metrics; records: string[] }
export type Interval = { id: number; start: string; end: string | null }
export type Workout = {
  id: string; name: string; notes: string; partial: boolean; status: 'active' | 'finished' | 'detached'
  start: string; end: string | null; activity: number | null; activity_name: string | null; task_type_id: number | null
  intervals: Interval[]; duration_seconds: number; resumable: boolean; exercises: WorkoutExercise[]
}
export type Settings = {
  task_type_ids: number[]; unit: Unit; names: string[]; rest_seconds: number; auto_rest: boolean
  rest_overrides: Record<string, number>; increment: number; habit_id: number | null; habit_minutes: number; habit_time_only: boolean
}
type Choice = { id: number; name: string }
export type Snapshot = {
  revision: number; enabled: boolean; settings: Settings; types: Choice[]; habits: Choice[]
  plans: (Choice & { task_type_id: number; start: string; end: string })[]
  timezone: string; current: number | null; library: Record<string, Exercise>; workouts: Record<string, Workout>
}
type Target = { workout: string }
type Lift = Target & { exercise: string }
export type Command =
  | { action: 'configure'; settings: Partial<Settings> & { enabled?: boolean; create_type?: string } }
  | { action: 'start'; name: string; task_type_id?: number; planned_block_id?: number; repeat?: string; resume?: string; expected_current: number | null }
  | { action: 'historical'; name: string; start: string; end: string; task_type_id?: number }
  | { action: 'finish' } & Target
  | { action: 'discard'; delete_time: boolean } & Target
  | { action: 'merge'; other: string } & Target
  | { action: 'relink'; attach?: number; restore_type?: true } & Target
  | { action: 'create'; custom: Exercise }
  | { action: 'add'; exercises: string[] } & Target
  | { action: 'remove' } & Lift
  | { action: 'move'; position: number } & Lift
  | { action: 'update'; name?: string; notes?: string; partial?: boolean; exercise?: string } & Target
  | { action: 'log'; sets: (SetInput & { id: string })[] } & Lift
  | { action: 'edit'; set_id: string; sets: [SetInput]; expected_set?: WorkoutSet } & Lift
  | { action: 'delete'; set_id: string; expected_set?: WorkoutSet } & Lift

export type Write = Command & { operation_id: string; at: string }

export const workoutsByDate = (snapshot: Snapshot) => Object.values(snapshot.workouts).sort((a, b) => Date.parse(b.start) - Date.parse(a.start))
export const activeWorkout = (snapshot?: Snapshot | null) => snapshot?.enabled
  ? Object.values(snapshot.workouts).find(workout => workout.status === 'active') : undefined
export const recordedWork = (set: WorkoutSet) => set.done && set.kind !== 'warm-up'

export function previousWork(snapshot: Snapshot, workout: Workout, exercise: string) {
  for (const item of workoutsByDate(snapshot)) {
    if (item.status === 'active' || Date.parse(item.start) >= Date.parse(workout.start)) continue
    const lift = item.exercises.find(lift => lift.id === exercise)
    if (lift?.metrics.count) return lift.sets.filter(recordedWork)
  }
  return []
}
export const elapsed = (workout: Workout, now: number) => workout.intervals.length
  ? Math.round(workout.intervals.reduce((sum, interval) => sum + Math.max(0, (interval.end ? Date.parse(interval.end) : now) - Date.parse(interval.start)), 0) / 1000)
  : workout.duration_seconds
export const setInput = ({ weight, unit, reps, seconds, left_reps, right_reps, kind, notes, done }: WorkoutSet): SetInput =>
  ({ weight, unit, reps, seconds, left_reps, right_reps, kind, notes, done })

export const numberLabel = (value: number) => Number(value.toFixed(2)).toString()
export const durationLabel = (seconds: number) => {
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  if (hours) return hours + 'h ' + minutes + 'm'
  if (minutes) return minutes + 'm'
  return seconds + 's'
}
export const clockLabel = (seconds: number) => {
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  return (hours ? hours + ':' + String(minutes).padStart(2, '0') : String(minutes)) + ':' + String(seconds % 60).padStart(2, '0')
}
export const dayLabel = (date: string, timeZone: string) => new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone }).format(new Date(date))

export function setLabel(set: SetInput, exercise: Exercise, compact = false) {
  const parts = []
  if (set.weight != null) {
    const suffix = exercise.mode === 'per hand' ? '/hand' : exercise.mode === 'assisted' ? ' assist' : ''
    parts.push((exercise.mode === 'added' ? '+' : '') + set.weight + ' ' + set.unit + suffix)
  }
  if (set.seconds != null) parts.push(set.seconds + ' s')
  if (set.reps != null) parts.push(set.reps + (exercise.mode === 'unilateral' ? '/side' : compact && set.weight != null ? '' : ' reps'))
  if (set.left_reps != null || set.right_reps != null) parts.push((set.left_reps ?? '–') + ' left / ' + (set.right_reps ?? '–') + ' right')
  return parts.join(' × ') || 'No measurements'
}

export const convertLoad = (weight: number, from: Unit, to: Unit) =>
  from === to ? weight : to === 'kg' ? weight * 0.45359237 : weight / 0.45359237

export function measure(sets: WorkoutSet[], mode: Exercise['mode'], unit: Unit): Metrics {
  const counted = sets.filter(recordedWork)
  const weightVolume = mode === 'total' || mode === 'per hand' || mode === 'unilateral'
  const result: Metrics = { count: counted.length, reps: 0, seconds: 0, max: null, volume: null, best: {}, one_rm: null }
  for (const set of counted) {
    const eachSide = Math.max(set.left_reps ?? 0, set.right_reps ?? 0)
    const reps = mode === 'unilateral' ? (set.reps ? set.reps * 2 : (set.left_reps ?? 0) + (set.right_reps ?? 0)) : set.reps ?? 0
    const effort = mode === 'unilateral' ? set.reps ?? eachSide : reps
    result.reps += reps
    result.seconds += set.seconds ?? 0
    if (mode === 'bodyweight') result.best.bodyweight = Math.max(effort, result.best.bodyweight ?? 0)
    if (set.weight == null || !effort) continue
    const raw = Number(set.weight)
    const weight = convertLoad(raw, set.unit, unit)
    const weightKey = String(Number(weight.toFixed(3)))
    result.best[weightKey] = Math.max(effort, result.best[weightKey] ?? 0)
    if (mode === 'assisted') continue
    result.max = Math.max(weight, result.max ?? 0)
    if (weightVolume) {
      result.volume = (result.volume ?? 0) + weight * reps * (mode === 'per hand' ? 2 : 1)
      if (effort <= 10) result.one_rm = Math.max(result.one_rm ?? 0, effort === 1 ? weight : weight * (1 + effort / 30))
    }
  }
  return result
}

const emptyLift = (id: string, unit: Unit): WorkoutExercise => ({ id, notes: '', sets: [], records: [], metrics: measure([], 'total', unit) })

function stop(workout: Workout, at: string) {
  workout.intervals = workout.intervals.map(interval => interval.end ? interval : { ...interval, end: at })
  workout.status = 'finished'
  workout.end = at
  workout.duration_seconds = elapsed(workout, Date.parse(at))
}

export function preview(snapshot: Snapshot, writes: Write[]): Snapshot {
  if (!writes.length) return snapshot
  const view = structuredClone(snapshot)
  for (const write of writes) {
    const { action, operation_id: id, at } = write
    const active = activeWorkout(view)
    if (action === 'configure') {
      const { enabled, create_type, ...settings } = write.settings
      if (enabled === false) view.enabled = false
      Object.assign(view.settings, settings)
      if (create_type) {
        const existing = view.types.find(type => type.name === create_type)
        if (existing) view.settings.task_type_ids = [existing.id]
      }
      if ('unit' in settings) for (const workout of Object.values(view.workouts)) {
        for (const lift of workout.exercises) lift.metrics = measure(lift.sets, view.library[lift.id]?.mode, view.settings.unit)
      }
      continue
    }
    if (action === 'start' || action === 'historical') {
      if (view.workouts[id]) continue
      const running = action === 'start'
      const start = running ? at : write.start
      const end = running ? null : write.end
      const repeated = running && write.repeat ? view.workouts[write.repeat] : null
      const resume = running && write.resume ? view.workouts[write.resume] : null
      if (running && active) stop(active, at)
      const interval = { id: -1, start, end }
      if (resume) {
        resume.intervals.push(interval)
        resume.status = 'active'
        resume.end = null
        resume.resumable = false
      } else view.workouts[id] = {
        id, start, end, duration_seconds: end ? Math.max(0, (Date.parse(end) - Date.parse(start)) / 1000) : 0,
        activity: null, activity_name: null, task_type_id: write.task_type_id ?? view.settings.task_type_ids[0] ?? null,
        resumable: false, status: running ? 'active' : 'finished', name: write.name, notes: '', partial: false,
        intervals: [interval], exercises: repeated ? repeated.exercises.map(lift => emptyLift(lift.id, view.settings.unit)) : [],
      }
      continue
    }
    if (action === 'create') { view.library[id] = write.custom; continue }
    const workout = view.workouts[write.workout]
    if (!workout) continue
    if (action === 'discard') {
      if (workout.status === 'active') view.current = null
      delete view.workouts[workout.id]
    } else if (action === 'finish') {
      stop(workout, at)
      view.current = null
    } else if (action === 'merge') {
      const other = view.workouts[write.other]
      if (!other) continue
      workout.intervals = [...workout.intervals, ...other.intervals].sort((a, b) => Date.parse(a.start) - Date.parse(b.start))
      workout.status = other.status
      workout.end = other.end
      workout.activity = other.activity
      workout.task_type_id = other.task_type_id
      workout.activity_name = other.activity_name
      workout.partial ||= other.partial
      workout.resumable = other.resumable
      workout.notes = [workout.notes, other.notes].filter(Boolean).join('\n')
      for (const item of other.exercises) {
        const match = workout.exercises.find(lift => lift.id === item.id)
        if (!match) workout.exercises.push(item)
        else {
          match.sets = [...match.sets, ...item.sets]
          match.notes = [match.notes, item.notes].filter(Boolean).join('\n')
          match.metrics = measure(match.sets, view.library[match.id]?.mode, view.settings.unit)
        }
      }
      delete view.workouts[other.id]
    } else if (action === 'relink' && write.attach != null) {
      const time = Object.values(view.workouts).find(item => item.activity === write.attach)
      if (!time) continue
      const { status, start, end, intervals, activity, activity_name, task_type_id, duration_seconds, resumable } = time
      Object.assign(workout, { status, start, end, intervals, activity, activity_name, task_type_id, duration_seconds, resumable })
      delete view.workouts[time.id]
    } else if (action === 'update' && !write.exercise) {
      if (write.name !== undefined) workout.name = write.name
      if (write.notes !== undefined) workout.notes = write.notes
      if (write.partial !== undefined) workout.partial = write.partial
    } else if (action === 'add') {
      for (const id of write.exercises) if (!workout.exercises.some(lift => lift.id === id)) workout.exercises.push(emptyLift(id, view.settings.unit))
    } else if ('exercise' in write) {
      const index = workout.exercises.findIndex(lift => lift.id === write.exercise)
      if (index < 0) continue
      const lift = workout.exercises[index]
      if (action === 'remove') workout.exercises.splice(index, 1)
      if (action === 'move') workout.exercises.splice(write.position, 0, ...workout.exercises.splice(index, 1))
      if (action === 'update' && write.notes !== undefined) lift.notes = write.notes
      if (action === 'log') {
        const newSets = write.sets.filter(set => !lift.sets.some(saved => saved.id === set.id))
        lift.sets.push(...newSets.map(set => ({ ...set, completed: set.done ? at : null })))
      }
      if (action === 'edit') lift.sets = lift.sets.map(set => set.id !== write.set_id ? set : {
        ...write.sets[0], id: set.id, completed: write.sets[0].done ? set.completed ?? at : null,
      })
      if (action === 'delete') lift.sets = lift.sets.filter(set => set.id !== write.set_id)
      if (action === 'log' || action === 'edit' || action === 'delete') lift.metrics = measure(lift.sets, view.library[lift.id]?.mode, view.settings.unit)
    }
  }
  return view
}

type Observation = { values: string; intervalIds?: number[] }

function instant(value: string | null | undefined) {
  if (!value) return null
  const fraction = value.match(/\.(\d+)(?:Z|[+-]\d{2}:\d{2})$/)?.[1].replace(/0+$/, '')
  return new Date(value).toISOString().slice(0, 19) + (fraction ? '.' + fraction : '') + 'Z'
}

function observedSet(set?: WorkoutSet) {
  return set && [
    set.id, set.weight == null ? null : Number(set.weight), set.unit ?? 'kg',
    set.reps ?? null, set.seconds ?? null, set.left_reps ?? null, set.right_reps ?? null,
    set.kind ?? 'working', set.notes?.trim() ?? '', set.done ?? true, instant(set.completed),
  ]
}

export function sameSet(current: WorkoutSet | undefined, expected: WorkoutSet) {
  return JSON.stringify(observedSet(current)) === JSON.stringify(observedSet(expected))
}

function observe(values: unknown, intervals?: Interval[]): Observation {
  const ranges = intervals?.map(interval => [instant(interval.start), instant(interval.end)])
  return {
    values: JSON.stringify(ranges ? [values, ranges] : values ?? null),
    ...(intervals && { intervalIds: intervals.map(interval => interval.id) }),
  }
}

export function sameObservation(expected: Observation | string, latest: Observation) {
  if (typeof expected === 'string') return !latest.intervalIds && expected === latest.values
  if (expected.values !== latest.values) return false
  return expected.intervalIds?.every((id, index) => id < 0 || id === latest.intervalIds?.[index]) ?? true
}

export function observed(snapshot: Snapshot, write: Write): Observation {
  const workout = 'workout' in write ? snapshot.workouts[write.workout] : undefined
  const lift = 'exercise' in write ? workout?.exercises.find(item => item.id === write.exercise) : undefined
  switch (write.action) {
    case 'start': return observe(snapshot.current)
    case 'configure': return observe(Object.keys(write.settings).map(key => key === 'enabled' ? snapshot.enabled : snapshot.settings[key as keyof Settings]))
    case 'edit': case 'delete': return observe(observedSet(lift?.sets.find(set => set.id === write.set_id)))
    case 'update': return observe([Boolean(workout), write.notes === undefined ? null : (write.exercise ? lift?.notes : workout?.notes)?.trim(),
      write.name === undefined ? null : workout?.name.trim(), write.partial === undefined ? null : workout?.partial ?? false])
    case 'discard': return observe(workout && [
      workout.name.trim(), workout.notes?.trim() ?? '', workout.partial ?? false, workout.status,
      workout.exercises.map(item => [item.id, item.notes?.trim() ?? '', item.sets.map(observedSet)]),
    ], workout?.intervals)
    case 'remove': return observe(lift && [lift.notes?.trim() ?? '', lift.sets.map(observedSet)])
    case 'move': return observe(workout?.exercises.map(item => item.id))
    case 'merge': case 'relink': case 'finish': return observe(workout?.status, workout?.intervals)
    default: return observe([snapshot.enabled, Boolean(workout), Boolean(lift)])
  }
}
