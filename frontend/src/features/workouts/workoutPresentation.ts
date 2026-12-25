import { calendarIsoDateInTimeZone } from '../../lib/time'
import { convertLoad, recordedWork, workoutsByDate, type Exercise, type Snapshot, type Workout, type WorkoutSet } from './workoutModel'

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
