import type { ReactNode } from 'react'
import { muted } from './workoutStyles'
import { clockLabel, elapsed, type Snapshot, type Workout, type WorkoutExercise, type Write } from './workoutModel'
import { recordDate, reviewComparison, reviewEffect, setDetails, setChange } from './workoutPresentation'
import { useWorkoutClock } from './useWorkouts'

const panel = 'my-3 grid gap-2 rounded-lg bg-surface-container-low p-3 text-sm wrap-anywhere dark:bg-dark-surface-container'
const Flag = ({ children }: { children: ReactNode }) => <strong className="font-semibold">{children} · </strong>

/** Lists everything an exercise removal deletes. `before` marks work that arrived after the user first confirmed. */
export function ExerciseContents({ lift, before, compared, snapshot }: {
  lift: WorkoutExercise; before?: WorkoutExercise; compared?: boolean; snapshot: Snapshot
}) {
  const exercise = snapshot.library[lift.id]
  const removed = before?.sets.filter(set => !lift.sets.some(item => item.id === set.id)) ?? []
  const notesChanged = compared && (before?.notes ?? '').trim() !== lift.notes.trim()
  return <div>
    <p className="font-medium">{compared && !before && <Flag>New</Flag>}{exercise?.name ?? lift.id}</p>
    {(lift.notes || notesChanged) && <p className="whitespace-pre-wrap">{notesChanged && <Flag>Changed</Flag>}Notes: {lift.notes || 'None'}</p>}
    {!lift.sets.length && <p>No sets</p>}
    <ul>
      {lift.sets.map((set, index) => {
        const change = compared && setChange(set, before?.sets.find(item => item.id === set.id))
        return <li className="whitespace-pre-wrap" key={set.id}>{index + 1}. {change && <Flag>{change}</Flag>}{setDetails(set, exercise)}</li>
      })}
      {removed.map(set => <li className="whitespace-pre-wrap" key={set.id}><Flag>Already removed</Flag>{setDetails(set, exercise)}</li>)}
    </ul>
  </div>
}

export function WorkoutContents({ workout, before, snapshot }: { workout: Workout; before?: Workout; snapshot: Snapshot }) {
  const now = useWorkoutClock()
  const changed = (value: (item: Workout) => unknown) => before && value(before) !== value(workout) && <Flag>Changed</Flag>
  const ranges = (item: Workout) => item.intervals.map(interval => [interval.start, interval.end].map(at => at && Date.parse(at))).join()
  const removed = before?.exercises.filter(lift => !workout.exercises.some(item => item.id === lift.id)) ?? []
  return <>
    <p>{changed(item => item.name.trim())}<span className="font-medium">{workout.name}</span></p>
    <p>{changed(item => item.status + item.partial)}{{ active: 'Active', finished: 'Finished', detached: 'Disconnected' }[workout.status]}{workout.partial && ' · Partial'}</p>
    <div><p>{changed(ranges)}Recorded time: {clockLabel(elapsed(workout, now))}</p>
      <ul>{workout.intervals.map((interval, index) => <li key={index}>
        {recordDate(interval.start, snapshot.timezone)} – {interval.end ? recordDate(interval.end, snapshot.timezone) : 'now'}</li>)}</ul></div>
    {(workout.notes || before?.notes) && <p className="whitespace-pre-wrap">{changed(item => item.notes.trim())}Notes: {workout.notes || 'None'}</p>}
    {!workout.exercises.length && <p>No exercises</p>}
    {workout.exercises.map(lift => <ExerciseContents key={lift.id} lift={lift} snapshot={snapshot}
      compared={Boolean(before)} before={before?.exercises.find(item => item.id === lift.id)} />)}
    {removed.map(lift => <p key={lift.id}><Flag>Already removed</Flag>{snapshot.library[lift.id]?.name ?? lift.id}</p>)}
  </>
}

export function DeletedWork({ children }: { children: ReactNode }) {
  return <section aria-label="Work to delete" tabIndex={0} className={panel + ' max-h-72 overflow-y-auto focus-visible:outline-2 focus-visible:outline-accent'}>{children}</section>
}

export function ChangeReview({ write, before, snapshot }: { write: Write; before?: Workout; snapshot: Snapshot }) {
  const workout = 'workout' in write ? snapshot.workouts[write.workout] : undefined
  const known = workout ?? before
  const exerciseId = 'exercise' in write ? write.exercise : undefined
  const lift = workout?.exercises.find(item => item.id === exerciseId)
  const priorLift = before?.exercises.find(item => item.id === exerciseId)
  const rows = reviewComparison(write, snapshot)
  const overwritten = rows.filter(row => row.latest !== row.pending)
  return <>
    <p className={muted}>{reviewEffect(write, snapshot)}</p>
    {known && <p className="mt-3 text-sm font-medium wrap-anywhere">
      {exerciseId && (snapshot.library[exerciseId]?.name ?? exerciseId) + ' · '}{known.name} · {recordDate(known.start, snapshot.timezone)}</p>}
    {!snapshot.enabled && write.action !== 'configure' && <p className="mt-3 text-sm">Enable Workouts to see the latest saved version.</p>}
    {'workout' in write && snapshot.enabled && !workout && <p className="mt-3 text-sm">This workout is no longer available.</p>}
    {rows.length > 0 && <div className={panel}>
      <table className="w-full table-fixed text-left align-top">
        <thead><tr><td className="w-1/4" /><th scope="col" className="font-medium">Latest saved</th><th scope="col" className="font-medium">Your change</th></tr></thead>
        <tbody>{rows.map(row => <tr key={row.label} className="align-top">
          <th scope="row" className="py-1 pr-2 font-medium">{row.label}</th>
          <td className="py-1 pr-2 whitespace-pre-wrap">{row.latest}</td><td className="py-1 whitespace-pre-wrap">{row.pending}</td>
        </tr>)}</tbody>
      </table>
      <p>{overwritten.length ? 'Retry will overwrite: ' + overwritten.map(row => row.label).join(', ') + '.' : 'Both versions match.'}</p>
    </div>}
    {write.action === 'discard' && workout && <DeletedWork><WorkoutContents workout={workout} before={before} snapshot={snapshot} /></DeletedWork>}
    {write.action === 'remove' && lift && <DeletedWork>
      <ExerciseContents lift={lift} before={priorLift} compared={Boolean(before)} snapshot={snapshot} /></DeletedWork>}
  </>
}
