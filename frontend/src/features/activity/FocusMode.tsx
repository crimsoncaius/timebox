import { plannerSync } from '../battle-plan/plannerSync'
import { localCompletion } from '../battle-plan/localCompletion'
import { ContextualHelp } from '../../components/ContextualHelp'
import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { useReadinessCoordinator } from '../readiness/readinessCoordinator'
import { api, type BattleTask, type Subtask } from '../../lib/api'
import { ApiHttpError } from '../../lib/api/client'
import { ActivityTracking } from './ActivityTracking'
import { getActivityRepository } from './activityRepository'
import { getFocusController } from './focusController'
import { observeFocusWake } from './focusWake'
import { SettingsRow, SettingsToggle } from '../../components/SettingsControls'
import { UndoNotice } from '../../components/UndoNotice'
import { useUndoNotice } from '../../components/useUndoNotice'

export function FocusWakeSettings() {
  const controller = getFocusController()
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot)
  return <SettingsRow label="Keep display awake in Focus">
    <ContextualHelp title="Keep display awake in Focus">Browser and battery policy apply; manual locking still works.</ContextualHelp>
    <SettingsToggle label="Keep display awake in Focus" checked={state.wake} onChange={controller.setWake} />
  </SettingsRow>
}
export function FocusHost({ children }: { children: ReactNode }) {
  const controller = getFocusController(), repository = getActivityRepository()
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot)
  const activity = useSyncExternalStore(repository.subscribe, repository.getSnapshot)
  const visible = state.active && !state.planning && !!activity.snapshot?.current
  const [wakeMessage, setWakeMessage] = useState('')
  // Completing the running Task closes Focus, so its Undo outlives that surface.
  const { notice, offer, dismiss } = useUndoNotice()
  useEffect(() => { window.dispatchEvent(new Event(visible ? 'timebox:focus-open' : 'timebox:focus-close')) }, [visible])
  useEffect(() => controller.reconcile(repository), [controller, repository, activity.snapshot])
  useEffect(() => {
    if (!visible) return
    const stop = observeFocusWake(state.wake, setWakeMessage)
    return () => { stop(); setWakeMessage('') }
  }, [visible, state.wake])
  return <><div hidden={visible} inert={visible}>{children}</div>{visible && <main aria-label="Focus" className="min-h-screen bg-surface dark:bg-dark-background text-on-surface dark:text-dark-on-surface p-6">
    <div className="fixed right-6 top-6 z-50 rounded-xl bg-surface dark:bg-dark-background"><button className="p-3" onClick={controller.exit}>Exit Focus</button></div>
    <div className="mx-auto max-w-xl pt-16"><p className="text-center uppercase tracking-widest">Focus</p><ActivityTracking taskTypes={activity.snapshot?.task_types ?? []} onChanged={() => {}} focus />
    <FocusTask key={activity.snapshot?.current?.task_id ?? 'none'} taskId={activity.snapshot?.current?.task_id ?? null}
      refreshedAt={activity.snapshot?.server_at} offer={offer} />
    {wakeMessage && <p className="text-sm text-center mt-8">{wakeMessage}</p>}{state.error && <p role="status">{state.error}</p>}</div>
  </main>}
    {notice && <UndoNotice key={notice.id} notice={notice} onDismiss={dismiss} onFailure={() => {}} />}</>
}
function FocusTask({ taskId, refreshedAt, offer }: {
  taskId: number | null
  /** Changes with every successful activity read, so another client's Task edits arrive too. */
  refreshedAt: string | undefined
  offer: ReturnType<typeof useUndoNotice>['offer']
}) {
  const readiness = useReadinessCoordinator()
  const [remoteTask, setTask] = useState<BattleTask | null>(null)
  const view = useSyncExternalStore(plannerSync?.subscribe ?? (() => () => {}), plannerSync?.current ?? (() => undefined))
  const local = view?.data?.tasks.items.find(t => t.id === taskId)
  const task = local ?? remoteTask
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  // Reads and writes share one order. A read is used only if nothing newer has been applied.
  const order = useRef({ next: 0, applied: 0 })
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  const load = useCallback(async () => {
    const request = ++order.current.next
    try {
      const { items } = await api.listBattleTasks('active')
      if (!alive.current || request < order.current.applied) return
      order.current.applied = request
      setTask(items.flatMap(t => [t, ...(t.session_tasks ?? [])]).find(t => t.id === taskId) ?? null)
    } catch { /* Keep the last confirmed instructions until the next refresh. */ }
  }, [taskId])
  const isLocal = !!local
  useEffect(() => { if (taskId != null && !isLocal) void load() }, [taskId, isLocal, refreshedAt, load])
  const write = async (action: () => Promise<void>, failed: (cause: unknown) => string) => {
    setBusy(true)
    order.current.applied = ++order.current.next
    try { await action(); setError('') }
    catch (cause) { setError(failed(cause)) }
    finally {
      // A read that overlapped this write may hold either side of it.
      order.current.applied = ++order.current.next
      setBusy(false)
    }
  }
  if (!task || task.id !== taskId) return null
  const latestTitle = (id: number) => plannerSync?.current().data?.tasks.items.find(t => t.id === taskId)?.subtasks.find(s => s.id === id)?.title
  // A queued check can be refused after Focus has shown it as saved.
  const refused = view?.conflicts.some(({ action }) => action?.kind === 'check' && action.expected?.title != null &&
    task.subtasks.some(s => s.id === (view.ids[action.target!] ?? action.target)))
  const check = (subtask: Subtask) => write(async () => {
    if (plannerSync && local) {
      await plannerSync.action({ kind: 'check', target: subtask.id, values: { checked: !subtask.checked },
        expected: { checked: subtask.checked, title: subtask.title } }, subtask.title)
      return
    }
    try {
      const next = await (subtask.checked ? api.uncheckSubtask : api.checkSubtask)(subtask.id, subtask.title)
      setTask(t => t?.id === task.id ? { ...t, subtasks: t.subtasks.map(s => s.id === next.id ? next : s) } : t)
    } catch (cause) {
      if (cause instanceof ApiHttpError && cause.status === 409) await load()
      throw cause
    }
  }, cause => (cause instanceof ApiHttpError && cause.status === 409) || (local && latestTitle(subtask.id) !== subtask.title)
    ? 'This Subtask changed. Review it before checking.' : 'Could not update Subtask.')
  const complete = () => write(async () => {
    if (plannerSync && local && !local.recurring_template_id && !local.recurrence_kind) {
      const undo = await localCompletion(local, true)
      offer({ title: local.title, label: local.title + ' completed', ariaLabel: 'Task completion undo',
        kind: 'completion', targetId: local.id, undo })
      return
    }
    const next = await api.completeBattleTask(task.id)
    setTask(t => t?.id === task.id ? next.task : t)
    readiness.observeTasks([next.task])
    const removed = next.removed_planned_block_ids.length
    offer({
      title: next.task.title, label: `${next.task.title} completed`, ariaLabel: 'Task completion undo',
      kind: 'completion', targetId: next.task.id,
      detail: `${removed} future Planned ${removed === 1 ? 'Block' : 'Blocks'} removed.`,
      undo: async () => {
        const restored = await api.undoBattleTaskCompletion(next.task.id, next.undo_token)
        order.current.applied = ++order.current.next
        setTask(t => t?.id === restored.id ? restored : t)
        readiness.observeTasks([restored])
        window.dispatchEvent(new Event('timebox:focus-task-changed'))
      },
    })
    window.dispatchEvent(new Event('timebox:focus-task-changed'))
  }, () => 'Could not complete Task. Try again.')
  return <section className="mt-6"><h2>{task.title}</h2>{task.description && <p>{task.description}</p>}{error && <p role="alert">{error}</p>}
    {refused && <p role="status">A Subtask check wasn’t saved. Review saved changes.</p>}
    {task.subtasks.map(subtask => <label className="block" key={subtask.id}><input type="checkbox" checked={subtask.checked}
      disabled={busy || task.status === 'completed'} onChange={() => void check(subtask)} />{subtask.title}</label>)}
    {task.status !== 'completed' && <button disabled={busy} onClick={() => void complete()}>Complete Task</button>}
  </section>
}
