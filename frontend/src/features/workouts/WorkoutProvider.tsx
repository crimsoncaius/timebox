import { useEffect, useState, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { getActivityRepository } from '../activity/activityRepository'
import { plannerKey } from '../../lib/plannerSession'
import { WorkoutContext, type DeviceAlerts, type Rest } from './useWorkouts'
import { audioContext } from './restSound'
import { WorkoutStore } from './workoutStore'

function readLocal<T>(key: string, fallback: T): T {
  try { const value = localStorage.getItem(key); return value ? JSON.parse(value) : fallback } catch { return fallback }
}

const noAlerts: DeviceAlerts = { sound: false, vibration: false }

export function WorkoutProvider({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  const [store] = useState(() => new WorkoutStore(plannerKey('workouts:v1'), () => { void getActivityRepository().refresh() }))
  const restKey = plannerKey('workouts:rest')
  const alertsKey = plannerKey('workouts:alerts')
  const [rest, saveRest] = useState<Rest | null>(() => readLocal(restKey, null))
  const [alerts, saveAlerts] = useState<DeviceAlerts>(() => readLocal(alertsKey, noAlerts))
  const setRest = (next: Rest | null) => {
    saveRest(next)
    try { localStorage.setItem(restKey, JSON.stringify(next)) } catch { /* Rest still runs in this tab. */ }
  }
  const setAlerts = (changes: Partial<DeviceAlerts>) => {
    const next = { ...readLocal(alertsKey, alerts), ...changes }
    try {
      localStorage.setItem(alertsKey, JSON.stringify(next))
      saveAlerts(next)
    } catch { saveAlerts({ ...alerts, ...changes }) /* Alerts still apply in this tab. */ }
  }

  useEffect(() => { void store.refresh() }, [store, pathname])
  useEffect(() => {
    const refresh = () => { if (document.visibilityState === 'visible') void store.refresh() }
    const repo = getActivityRepository()
    let current = repo.getSnapshot().snapshot?.cursor
    const unsubscribe = repo.subscribe(() => {
      const cursor = repo.getSnapshot().snapshot?.cursor
      if (cursor !== current) { current = cursor; refresh() }
    })
    const timer = setInterval(refresh, 4000)
    window.addEventListener('focus', refresh)
    window.addEventListener('online', refresh)
    window.addEventListener('storage', store.storageChanged)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      unsubscribe()
      clearInterval(timer)
      window.removeEventListener('focus', refresh)
      window.removeEventListener('online', refresh)
      window.removeEventListener('storage', store.storageChanged)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [store])

  useEffect(() => {
    const changed = (event: StorageEvent) => {
      if (event.key === alertsKey || event.key === null) saveAlerts(readLocal(alertsKey, noAlerts))
    }
    window.addEventListener('storage', changed)
    return () => window.removeEventListener('storage', changed)
  }, [alertsKey])

  useEffect(() => {
    if (!rest || rest.end <= Date.now()) return
    const timer = window.setTimeout(() => {
      if (alerts.vibration) navigator.vibrate?.(350)
      if (alerts.sound && audioContext) {
        const tone = audioContext.createOscillator()
        const level = audioContext.createGain()
        level.gain.value = 0.13
        tone.frequency.value = 740
        tone.connect(level).connect(audioContext.destination)
        tone.start()
        tone.stop(audioContext.currentTime + 0.35)
      }
    }, rest.end - Date.now())
    return () => clearTimeout(timer)
  }, [alerts, rest])

  return <WorkoutContext.Provider value={{ store, rest, setRest, alerts, setAlerts }}>{children}</WorkoutContext.Provider>
}
