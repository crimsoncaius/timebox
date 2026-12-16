import { useEffect, useState, useSyncExternalStore } from 'react'
import { api, type ActualBlock, type BattleTask } from '../../lib/api'
import { plannerSync } from '../battle-plan/plannerSync'
import { fetchJson } from '../../lib/api/client'
import { blockIdentityText } from '../../lib/blockIdentity'
import { formatBlockDuration, formatRunningTime } from '../../lib/duration'
import { errorMessage } from '../../lib/errors'
import { ActivityActualEditor } from './ActivityActualEditor'
import { ActivitySwitchDialog } from './ActivitySwitchDialog'
import { ActivityTrackingStatus } from './ActivityTrackingStatus'
import { getActivityRepository, type ActivityRepository } from './activityRepository'
import { localActivityTime } from './activityTime'
import { isSameRunningActual, saveRunningActual } from './saveRunningActual'

type ActivityPanel = { view: 'summary' } | { view: 'details' | 'notes'; actual: ActualBlock; timezone: string }

const actionClass = 'min-h-11 rounded-lg px-3 text-left font-medium hover:bg-surface-container dark:hover:bg-dark-surface-container-high'

function RunningTime({ actual, repository, compact = false }: { actual: ActualBlock; repository: ActivityRepository; compact?: boolean }) {
  const [now, setNow] = useState(repository.now)
  useEffect(() => {
    const timer = setInterval(() => setNow(repository.now()), 1000)
    return () => clearInterval(timer)
  }, [repository])
  const seconds = Math.max(0, Math.floor((now - Date.parse(actual.start_at)) / 1000))
  const label = seconds < 60 ? `${seconds}s` : formatBlockDuration(seconds / 60)
  return <span className="shrink-0 whitespace-nowrap tabular-nums">{compact ? label : formatRunningTime(seconds, false)}</span>
}

export function CurrentActivityControl({ repository = getActivityRepository() }: { repository?: ActivityRepository } = {}) {
  const { snapshot, offline, pending, busy: syncing, error } = useSyncExternalStore(repository.subscribe, repository.getSnapshot)
  const [panel, setPanel] = useState<ActivityPanel | null>(null)
  const [busy, setBusy] = useState(false)
  const [stopError, setStopError] = useState('')
  useEffect(() => {
    if (!repository.getSnapshot().snapshot) void repository.refresh()
  }, [repository])

  const current = snapshot?.current
  const timezone = snapshot?.reporting_timezone ?? 'UTC'
  const identity = current ? blockIdentityText(current) : null
  const close = () => { if (!busy) setPanel(null) }
  const back = () => setPanel({ view: 'summary' })

  async function stop() {
    if (!current || busy || syncing) return
    setBusy(true)
    setStopError('')
    try {
      const stopped = await repository.command('stop', undefined, undefined, false, undefined, { targetId: current.id })
      if (!stopped) setStopError(repository.getSnapshot().error || 'Could not stop tracking. Check the current activity.')
    } finally { setBusy(false) }
  }

  return <>
    {current && <div className="flex min-w-0 max-w-72 items-center rounded-full bg-done-tint text-done dark:bg-done-dark-tint dark:text-done-dark">
      <button type="button" aria-label={`Current Activity: ${identity}`} aria-haspopup="dialog" aria-expanded={panel !== null} title={identity ?? undefined}
      className="inline-flex min-h-11 min-w-0 items-center gap-1 rounded-l-full pl-2 text-xs font-medium hover:bg-done-border focus-visible:outline-2 focus-visible:outline-accent sm:min-h-9 sm:gap-2 sm:pl-3 dark:hover:bg-done-dark-border"
      onClick={back}>
      <span className="hidden size-2 shrink-0 rounded-full bg-current sm:inline" aria-hidden="true" />
      <span className="hidden truncate min-[420px]:inline">{identity}</span>
      <RunningTime actual={current} repository={repository} compact />
      </button>
      <button type="button" disabled={syncing || busy} aria-label="Stop current activity now" title="Stop current activity now" onClick={() => void stop()}
        className="grid size-11 shrink-0 place-items-center rounded-full hover:bg-done-border disabled:opacity-50 sm:size-9 dark:hover:bg-done-dark-border"><span className="size-3 rounded-xs bg-current" aria-hidden /></button>
    </div>}
    {stopError && <div role="alert" className="absolute top-full right-2 max-w-sm rounded-lg border border-outline-variant bg-surface p-3 text-sm shadow-lg">{stopError} <button className="underline" onClick={() => setStopError('')}>Dismiss</button></div>}
    {panel && <ActivitySwitchDialog open onClose={close} title={panel.view === 'details' ? 'Edit current activity' : panel.view === 'notes' ? 'Current activity notes' : 'Current Activity'}>
      {panel.view === 'summary' && (current ? (
        <div className="space-y-3">
          <p className="wrap-anywhere font-headline text-lg">{identity}</p>
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-done dark:text-done-dark">Recording · <RunningTime actual={current} repository={repository} /></p>
            <ActivityTrackingStatus flags={{ offline, pending, busy: syncing, error, hasSnapshot: true }} retryDisabled={syncing} onRetry={() => void repository.retry()} />
          </div>
          <div className="grid gap-1 border-t border-outline-variant pt-2 dark:border-dark-outline-variant">
            <button type="button" className={actionClass} onClick={() => setPanel({ view: 'details', actual: current, timezone })}>Edit details</button>
            <button type="button" className={actionClass} onClick={() => setPanel({ view: 'notes', actual: current, timezone })}>
              Notes <span className="float-right font-normal text-on-surface-variant dark:text-dark-on-surface-variant">{current.task_id == null ? 'Supporting Note' : 'Task Description'}</span>
            </button>
          </div>
        </div>
      ) : <p role="status">Tracking has stopped.</p>)}
      {panel.view === 'details' && <ActivityActualEditor
        actual={panel.actual} draft={null} repository={repository}
        day={{ date: localActivityTime(panel.actual.start_at, panel.timezone).slice(0, 10), meta: { timezone: panel.timezone } }}
        taskTypes={snapshot?.task_types ?? [panel.actual.task_type]}
        onCreateTaskTypePath={async name => {
          const type = await api.createTaskType({ name })
          await repository.refresh()
          return type
        }}
        onBusyChange={setBusy} onClose={back}
      />}
      {panel.view === 'notes' && <CurrentActivityNotes actual={panel.actual} repository={repository} onClose={back} onBusyChange={setBusy} />}
    </ActivitySwitchDialog>}
  </>
}

function CurrentActivityNotes({ actual, repository, onClose, onBusyChange }: {
  actual: ActualBlock; repository: ActivityRepository; onClose: () => void; onBusyChange: (busy: boolean) => void
}) {
  const taskId = actual.task_id
  const [task, setTask] = useState<BattleTask | null>(null)
  const [draft, setDraft] = useState(taskId == null ? actual.note ?? '' : '')
  const [saving, setSaving] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [loadAttempt, setLoadAttempt] = useState(0)
  useEffect(() => {
    if (taskId == null) return
    const controller = new AbortController()
    const cached = plannerSync?.current().data?.tasks.items.find(row => row.id === taskId)
    const read = cached ? Promise.resolve(cached) : fetchJson<BattleTask>(`/tasks/${taskId}`, { signal: controller.signal })
    void read.then(result => {
      if (controller.signal.aborted) return
      setTask(result)
      setDraft(result.description ?? '')
    }, cause => {
      if (!controller.signal.aborted) setLoadError(errorMessage(cause, 'Could not load the Task Description.'))
    })
    return () => controller.abort()
  }, [taskId, loadAttempt])

  const label = taskId == null ? 'Supporting Note' : 'Task Description'
  const baseline = taskId == null ? actual.note ?? '' : task?.description ?? ''
  const latest = repository.getSnapshot().snapshot?.current
  const latestTask = latest?.id === actual.id && latest?.task_id === taskId ? latest.task : actual.task
  const readOnlyReason = task?.deleted_at || latestTask?.deleted_at ? 'This linked Task is in Trash.'
    : task?.archived_at || latestTask?.archived_at ? 'This linked Task is archived.'
      : task?.status === 'completed' || latestTask?.status === 'completed' ? 'This linked Task is completed.' : null
  const ready = taskId == null || task !== null

  async function save() {
    if (!ready || readOnlyReason || saving || draft === baseline) return
    setSaving(true)
    onBusyChange(true)
    setSaveError(null)
    try {
      if (taskId == null) await saveRunningActual(repository, actual, { note: draft.trim() ? draft : null })
      else {
        if (!isSameRunningActual(repository.getSnapshot().snapshot?.current, actual)) throw new Error('The Current Activity changed. Reopen its notes to edit.')
        if (plannerSync && task && !task.recurrence_kind) {
          await plannerSync.action({
            kind: 'edit', target: taskId, values: { description: draft }, expected: { description: baseline },
          }, task.title)
        } else await api.patchBattleTask(taskId, { description: draft })
      }
      onClose()
    } catch (cause) {
      setSaveError(errorMessage(cause, `Could not save the ${label}.`))
    } finally {
      setSaving(false)
      onBusyChange(false)
    }
  }

  return <form className="space-y-4" onSubmit={event => { event.preventDefault(); void save() }}>
    {(task?.title || latestTask?.title) && <p className="wrap-anywhere font-headline text-lg">{task?.title || latestTask?.title}</p>}
    {ready ? <label className="block font-medium">{label}<textarea readOnly={Boolean(readOnlyReason)} disabled={saving}
      className="mt-1 block w-full rounded-lg border border-outline-variant bg-surface-container-lowest p-3 font-normal dark:border-dark-outline-variant dark:bg-dark-surface"
      rows={5} value={draft} onChange={event => { setDraft(event.target.value); setSaveError(null) }} /></label>
      : loadError ? <p role="alert">{loadError} <button type="button" className="min-h-11 underline" onClick={() => { setLoadError(null); setLoadAttempt(attempt => attempt + 1) }}>Retry</button></p>
        : <p role="status">Loading {label}…</p>}
    {readOnlyReason && <p className="text-on-surface-variant dark:text-dark-on-surface-variant">{readOnlyReason} Its Task Description is read-only.</p>}
    {saveError && <p role="alert" className="text-error">{saveError} Your changes are kept.</p>}
    <div className="flex justify-end gap-2">
      <button type="button" disabled={saving} className="min-h-11 px-3" onClick={onClose}>{readOnlyReason ? 'Back' : 'Cancel'}</button>
      {!readOnlyReason && <button type="submit" disabled={!ready || saving || draft === baseline}
        className="min-h-11 rounded-lg bg-accent px-4 text-on-accent disabled:opacity-40 dark:bg-accent-dark dark:text-on-accent-dark">
        {saving ? 'Saving…' : taskId == null ? 'Save note' : 'Save description'}
      </button>}
    </div>
  </form>
}
