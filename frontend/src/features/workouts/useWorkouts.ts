import { createContext, useContext, useEffect, useState, useSyncExternalStore } from 'react'
import { activeWorkout, type Snapshot } from './workoutModel'
import type { WorkoutStore } from './workoutStore'

export type Rest = { end: number; workout: string }
export type DeviceAlerts = { sound: boolean; vibration: boolean }
export const WorkoutContext = createContext<{
  store: WorkoutStore
  rest: Rest | null
  setRest: (rest: Rest | null) => void
  alerts: DeviceAlerts
  /** Change only the given alerts. Another tab may have saved the rest. */
  setAlerts: (changes: Partial<DeviceAlerts>) => void
} | null>(null)
const noSubscribe = () => () => {}
const noState = () => null

export function useWorkouts() {
  const context = useContext(WorkoutContext)
  const state = useSyncExternalStore(context?.store.subscribe ?? noSubscribe, context?.store.getState ?? noState)
  return { context, state, snapshot: state?.snapshot, active: activeWorkout(state?.snapshot) }
}

export const workoutHref = (id: string) => '/workouts?workout=' + encodeURIComponent(id)
export const linkedWorkout = (snapshot: Snapshot | null | undefined, block: number) => snapshot?.enabled
  ? Object.values(snapshot.workouts).find(workout => workout.activity === block || workout.intervals.some(interval => interval.id === block))
  : undefined

export function useWorkoutClock() {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  return now
}
