import { ContextualHelp } from '../../components/ContextualHelp'
import { useEffect, useMemo, useState } from 'react'
import type { ActualBlock, BlockDraftPlacement, DayRead, TaskType } from '../../lib/api'
import { elapsedMinutes } from '../../lib/blockInterval'
import { addDaysIso } from '../../lib/time'
import { ActivityTimeField } from './ActivityTimeField'
import { resolveActivityTime, type ActivityTimeValue } from './activityTime'
import { useActualField, useActualTime } from './useActualField'
import { getActivityRepository, type ActivityCorrection, type ActivityRepository } from './activityRepository'
import { saveRunningActual } from './saveRunningActual'
import { TaskTypePathCombobox } from '../../components/TaskTypePathCombobox'
import { errorMessage } from '../../lib/errors'
import { formatBlockDuration } from '../../lib/duration'

type ActualDraft = BlockDraftPlacement & Partial<Pick<ActualBlock, 'start_at' | 'end_at' | 'name' | 'note'>>

const sameText = (a: string, b: string) => a.trim() === b.trim()

function savedTime(time: ActivityTimeValue) {
  const seconds = time.original?.match(/T\d\d:\d\d(:\d\d(?:\.\d+)?)/)?.[1] ?? ''
  return time.local.replace('T', ' ') + seconds + (time.occurrence ? ' (' + time.occurrence + ')' : '')
}

export function ActivityActualEditor({ actual, unavailable, draft, day, taskTypes, onSave, onCreate, onDelete, onClose, onDirtyChange, onBusyChange, onCreateTaskTypePath, repository }: {
  actual?: ActualBlock; draft: ActualDraft | null; day: { date: string; meta: Pick<DayRead['meta'], 'timezone'> }; taskTypes: TaskType[];
  unavailable?: boolean;
  onSave?: (patch: ActivityCorrection) => Promise<void>;
  onCreate?: (patch: ActivityCorrection & { name: string | null; note: string | null }) => Promise<void>;
  onDelete?: () => Promise<void>; onClose: () => void; onDirtyChange?: (dirty: boolean) => void;
  onBusyChange?: (busy: boolean) => void;
  onCreateTaskTypePath: (path: string) => Promise<TaskType>;
  repository?: ActivityRepository;
}) {
  const zone = day.meta.timezone
  const draftLocal = (minute: number) => `${addDaysIso(day.date, Math.floor(minute / 1440))}T${String(Math.floor(minute % 1440 / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`
  // A running editor stays bound to the Current Activity it opened on. An
  // ended recording follows the latest journal value of each untouched field.
  const [observed, setObserved] = useState(actual?.end_at === null ? actual : undefined)
  const running = observed != null
  const saved = observed ?? actual
  const start = useActualTime(saved?.start_at ?? draft?.start_at, draftLocal(draft?.start_minute ?? 0), zone, !saved)
  const end = useActualTime(saved?.end_at ?? draft?.end_at, draftLocal(draft?.end_minute ?? 0), zone, !saved)
  const name = useActualField(saved?.name ?? draft?.name ?? '', sameText)
  const note = useActualField(saved?.note ?? draft?.note ?? '', running ? Object.is : sameText)
  const type = useActualField(saved?.task_type_id ?? draft?.task_type_id ?? 0)
  // Activity can refresh before Day's picker list includes a new or renamed type.
  const availableTypes = useMemo(() => {
    const current = saved?.task_type
    if (!current || taskTypes.some(t => t.id === current.id && t.name === current.name)) return taskTypes
    return [...taskTypes.filter(t => t.id !== current.id), current]
  }, [saved?.task_type, taskTypes])
  const [pendingPath, setPendingPath] = useState<string>()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<{ message: string; draft?: boolean } | null>(null)
  const fields = [start, end, name, type, note]
  const dirty = fields.some(field => field.changed) || !!pendingPath
  const details = actual && !running ? [
    { field: start, label: 'Start', saved: savedTime(start.saved), draft: savedTime(start.value) },
    { field: end, label: 'End', saved: savedTime(end.saved), draft: savedTime(end.value) },
    { field: name, label: 'Block Name', saved: actual.name, draft: name.value },
    { field: type, label: 'Task Type', saved: actual.task_type.name, draft: availableTypes.find(t => t.id === type.value)?.name },
    { field: note, label: 'Note', saved: actual.note, draft: note.value },
  ] : []
  const conflicts = details.filter(({ field }) => field.conflict)
  const readOnly = running && Boolean(actual?.task?.archived_at || actual?.task?.deleted_at)
  const disabled = saving || readOnly || (actual != null && !dirty) || conflicts.length > 0
  const status = saving ? 'Saving recorded time…'
    : conflicts.length ? 'Review the changes below before saving.'
    : dirty ? 'Unsaved changes'
    : running ? 'Recording continues while you edit.'
    : actual ? 'Recorded time saved' : 'Choose a time range, then Create block.'
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange])
  useEffect(() => { onBusyChange?.(saving) }, [saving, onBusyChange])
  useEffect(() => () => onBusyChange?.(false), [onBusyChange])
  if (unavailable) return <section className="space-y-4 p-5">
    <h2>Actual Block</h2>
    <p role="alert">This recording is no longer on this Day. Copy any edits you want to keep before closing.</p>
    <dl>{details.filter(({ field }) => field.changed).map(({ label, draft }) => <div key={label}>
      <dt className="font-medium">{label}</dt>
      <dd className="wrap-anywhere whitespace-pre-wrap">{draft || 'Empty'}</dd>
    </div>)}</dl>
    <button type="button" className="min-h-11 px-3" onClick={onClose}>Close</button>
  </section>
  return <form aria-label={actual ? 'Edit Actual Block' : 'Add Actual Block'} className={`space-y-4 ${repository ? '' : 'rounded-2xl bg-surface-container-low p-5 dark:bg-dark-surface-container'}`} onSubmit={async e => {
    e.preventDefault()
    if (disabled) return
    setSaving(true)
    setError(null)
    try {
      if (actual && !running) {
        const patch: ActivityCorrection = {}
        if (start.changed) patch.start_at = resolveActivityTime(start.value, zone)
        if (end.changed) patch.end_at = resolveActivityTime(end.value, zone)
        if (name.changed) patch.name = name.value.trim() || null
        if (type.changed) patch.task_type_id = type.value
        if (note.changed) patch.note = note.value.trim() || null
        await onSave?.(patch)
      } else {
        const patch = {
          start_at: resolveActivityTime(start.value, zone),
          task_type_id: pendingPath ? undefined : type.value || undefined, task_type_path: pendingPath,
          name: name.value.trim() || null,
          note: running && note.value.trim() ? note.value : note.value.trim() || null,
        }
        if (running) {
          const journal = repository ?? getActivityRepository()
          await saveRunningActual(journal, observed, patch)
          const next = journal.getSnapshot().snapshot?.current
          if (!repository && next?.id === observed.id) setObserved(next)
        } else await onCreate?.({ ...patch, end_at: resolveActivityTime(end.value, zone) })
      }
      fields.forEach(field => field.reset())
      onDirtyChange?.(false)
      if (running && repository) onClose()
    } catch (cause) {
      setError({ message: errorMessage(cause, 'Could not save correction'), draft: !!actual })
    } finally { setSaving(false) }
  }}>
    {!repository && <div className="flex items-center gap-2"><h2>{running ? 'Current Activity' : actual ? 'Actual Block' : 'New Actual Block'}</h2><ContextualHelp title="Recording time">Recording time does not change Task Completion.</ContextualHelp></div>}
    {!running && actual?.end_at ? <p className="font-mono text-xs">{formatBlockDuration(elapsedMinutes({ start_at: actual.start_at, end_at: actual.end_at }))}</p> : null}
    <p className="text-xs">Reporting Time Zone: {zone}</p>
    <p role="status" className="text-xs text-on-surface-variant dark:text-dark-on-surface-variant">{status}</p>
    <fieldset disabled={saving || readOnly} className="space-y-4" onChange={() => setError(null)}>
      <ActivityTimeField label="Start" value={start.value} onChange={start.change} timezone={zone} />
      {!running && <ActivityTimeField label="End" value={end.value} onChange={end.change} timezone={zone} />}
      <label className="block">Block Name (optional)<input className="mt-1 block w-full rounded-lg border border-outline-variant bg-surface-container-lowest p-2 dark:border-dark-outline-variant dark:bg-dark-surface" maxLength={500} value={name.value} onChange={e => name.change(e.target.value)} /></label>
      <TaskTypePathCombobox
        key={actual?.id ?? "new"} pendingPath={pendingPath} onPendingPath={actual ? undefined : setPendingPath} automatic={!actual && !draft?.task_id} recommendationName={name.value} recommendationLinkedTaskName={actual?.task?.title} recommendationEnabled={!saving && !actual?.planned_block_id}
        label="Task Type"
        taskTypes={availableTypes}
        valueTaskTypeId={type.value || null}
        onSelectTaskTypeId={id => type.change(id ?? 0)}
        onCreateTaskTypePath={onCreateTaskTypePath}
      />
      <label className="block">{running ? 'Supporting Note' : 'Note'}<textarea className="mt-1 block w-full rounded-lg border border-outline-variant bg-surface-container-lowest p-2 dark:border-dark-outline-variant dark:bg-dark-surface" value={note.value} onChange={e => note.change(e.target.value)} /></label>
      {actual?.task ? <p>Task: {actual.task.title}</p> : null}
    </fieldset>
    {readOnly && <p>This Actual Block is linked to {actual?.task?.deleted_at ? 'a Task in Trash' : 'an archived Task'} and is read-only.</p>}
    {conflicts.length > 0 ? <div role="alert" className="space-y-2 rounded-lg bg-[#fbefd9] p-3 text-sm text-[#8a5300] dark:bg-[#33240f] dark:text-[#f0b86b]">
      <p>This recording changed elsewhere. Review the saved values.</p>
      <dl>{conflicts.map(({ label, saved }) => <div key={label}>
        <dt className="font-medium">{label}</dt>
        <dd className="wrap-anywhere whitespace-pre-wrap">{saved || 'Empty'}</dd>
      </div>)}</dl>
      <div className="flex flex-wrap gap-x-3">
        <button type="button" className="min-h-10 underline" disabled={saving} onClick={() => {
          conflicts.forEach(({ field }) => field.reset())
          setError(null)
        }}>Use saved values</button>
        <button type="button" className="min-h-10 underline" disabled={saving} onClick={() => {
          conflicts.forEach(({ field }) => field.keep())
          setError(null)
        }}>Keep my edits</button>
      </div>
    </div> : error && (!error.draft || dirty) ? <p role="alert" className="text-error">{error.message} Your changes are kept.</p> : null}
    <div className="flex flex-wrap items-center justify-end gap-2">
      {!running && actual && onDelete ? <button type="button" disabled={saving || conflicts.length > 0} className="mr-auto min-h-11 px-3 text-error" onClick={async () => {
        if (!window.confirm('Delete this Actual Block and leave its time unrecorded?')) return
        setSaving(true)
        try { await onDelete(); onDirtyChange?.(false) } catch (cause) {
          setError({ message: errorMessage(cause, 'Could not delete recording') })
        } finally { setSaving(false) }
      }}>Delete</button> : null}
      <button type="button" disabled={saving} className="min-h-11 px-3" onClick={onClose}>Cancel</button>
      <button className="min-h-11 rounded-lg bg-accent px-4 text-on-accent disabled:opacity-40 dark:bg-accent-dark dark:text-on-accent-dark" disabled={disabled}>{actual ? 'Save changes' : 'Create block'}</button>
    </div>
  </form>
}
