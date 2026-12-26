import { NotificationCentre } from './features/assistant/NotificationCentre'
import { FocusHost } from './features/activity/FocusMode'
import { BrowserCheckInHost } from './features/activity/BrowserCheckInHost'
import { createBrowserRouter, RouterProvider, useBlocker, Navigate, Route, Routes, useLocation, useSearchParams } from 'react-router-dom'
import { lazy, Suspense, useEffect, useLayoutEffect, useRef } from 'react'
import { HistoryPage } from './features/history/HistoryPage'
import { HomeRedirect } from './features/home/HomeRedirect'
import { SettingsPage } from './features/settings/SettingsPage'
import { TaskTypesPage } from './features/task-types/TaskTypesPage'
import { DayNavigation } from './features/today/dayNavigation'
import { TodayPage } from './features/today/TodayPage'
import { BattlePlanPage } from './features/battle-plan/BattlePlanPage'
import { multiUser } from './lib/plannerSession'
import { ReminderWatcher } from './components/ReminderWatcher'
import { ReadinessProvider } from './features/readiness/ReadinessProvider'
import { UndoFailureHost } from './components/UndoFailureHost'
import { ActivitySwitchUndoHost } from './features/activity/ActivitySwitchUndoHost'
import { AssistantHost } from './features/assistant/AssistantHost'
import { WorkoutProvider } from './features/workouts/WorkoutProvider'
import { ChangeHistoryPage } from './features/assistant/AssistantPage'

import { plannerSession } from './lib/plannerSession'
import { fetchVoid } from './lib/api/client'

const screens = new Map([
  ['/history', 'chronicle'], ['/change-history', 'change_history'], ['/task-types', 'task_types'],
  ['/habits', 'habits'], ['/time-goals', 'goals'], ['/assistant', 'assistant'],
  ['/battle-plan', 'battle_plan'], ['/settings', 'settings'],
])

const RecurringPage = lazy(() => import('./features/battle-plan/RecurringPage').then((module) => ({ default: module.RecurringPage })))
const HabitsPage = lazy(() => import('./features/habits/HabitsPage').then(module => ({ default: module.HabitsPage })))
const WorkoutsPage = lazy(() => import('./features/workouts/WorkoutsPage').then(module => ({ default: module.WorkoutsPage })))
const TimeGoalsPage = lazy(() => import('./features/time-goals/TimeGoalsPage').then(module => ({ default: module.TimeGoalsPage })))
const PlanNowPrototype = lazy(() => import('./features/activity/PlanNowPrototype'))

export function AppRoutes() {
  const location = useLocation()
  const view = new URLSearchParams(location.search).get('view')
  const screen = location.pathname.startsWith('/day/') ? 'day'
    : location.pathname === '/battle-plan' && view === 'recurring' ? 'recurring' : screens.get(location.pathname)
  const lastScreen = useRef<string | undefined>(undefined)
  useEffect(() => {
    if (!screen || lastScreen.current === screen || !plannerSession()?.analytics) return
    lastScreen.current = screen
    void fetchVoid('/analytics/screen?page=' + screen, { method: 'POST' }).catch(() => {})
  }, [screen])
  useLayoutEffect(() => {
    // Day owns its first-block/Now scroll. Opening details on the same page
    // must not move the background, but changing destinations starts at the top.
    if (!location.pathname.startsWith('/day/')) window.scrollTo({ top: 0, left: 0, behavior: 'instant' })
  }, [location.pathname, view])
  if (import.meta.env.DEV && location.pathname === '/prototype/297') {
    return <Suspense fallback={<p className="p-8">Loading prototype…</p>}><PlanNowPrototype /></Suspense>
  }
  return (
    <WorkoutProvider><ReadinessProvider>
      <BrowserCheckInHost />
      <UndoFailureHost />
      <ActivitySwitchUndoHost />
      {!multiUser && <ReminderWatcher />}
      <FocusHost><NotificationCentre><AppRouteContent /><AssistantHost /></NotificationCentre></FocusHost>
    </ReadinessProvider></WorkoutProvider>
  )
}

function AppRouteContent() {
  return <Routes>
        <Route path="/" element={<HomeRedirect />} />
        <Route path="/day/:date" element={<TodayPage />} />
        <Route path="/history" element={<HistoryPage />} />
        <Route path="/change-history" element={<ChangeHistoryPage plannerOnly={false} />} />
        <Route path="/task-types" element={<TaskTypesPage />} />
        <Route path="/habits" element={<Suspense fallback={<p className="p-8">Loading Habits…</p>}><HabitsPage /></Suspense>} />
        <Route path="/workouts" element={<Suspense fallback={<p className="p-8">Loading Workouts…</p>}><WorkoutsPage /></Suspense>} />
        <Route path="/time-goals" element={<Suspense fallback={<p className="p-8">Loading Time Goals…</p>}><TimeGoalsPage /></Suspense>} />
        <Route path="/assistant" element={null} />
        <Route path="/battle-plan" element={<BattlePlanRoute />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
}

function BattlePlanRoute() {
  const [params] = useSearchParams()
  return params.get('view') === 'recurring'
    ? <Suspense fallback={<p className="p-8 text-on-surface-variant">Loading Recurring…</p>}><RecurringPage /></Suspense>
    : <BattlePlanPage />
}

function BrowserRoutes() {
  const canLeave = useRef<(() => boolean) | null>(null)
  const blocker = useBlocker(() => canLeave.current?.() === false)
  useEffect(() => {
    if (blocker.state === 'blocked') blocker.reset()
  }, [blocker])
  return <DayNavigation.Provider value={canLeave}><AppRoutes /></DayNavigation.Provider>
}

let router: ReturnType<typeof createBrowserRouter> | undefined

export default function App() {
  router ??= createBrowserRouter([{ path: '*', element: <BrowserRoutes /> }])
  return <RouterProvider router={router} />
}
