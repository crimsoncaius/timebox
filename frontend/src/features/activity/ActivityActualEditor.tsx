import { ContextualHelp } from '../../components/ContextualHelp'
import { useEffect, useMemo, useState } from 'react'
import type { ActualBlock, BlockDraftPlacement, DayRead, TaskType } from '../../lib/api'
import { elapsedMinutes } from '../../lib/blockInterval'
import { addDaysIso } from '../../lib/time'
import { ActivityTimeField } from './ActivityTimeField'
import { activityTimeValue, resolveActivityTime, type ActivityTimeValue } from './activityTime'
import { getActivityRepository, type ActivityCorrection, type ActivityRepository } from './activityRepository'
import { saveRunningActual } from './saveRunningActual'
import { TaskTypePathCombobox } from '../../components/TaskTypePathCombobox'
import { errorMessage } from '../../lib/errors'
import { formatBlockDuration } from '../../lib/duration'

type ActualDraft = BlockDraftPlacement & Partial<Pick<ActualBlock, 'start_at' | 'end_at' | 'name' | 'note'>>

export function ActivityActualEditor({ actual, draft, day, taskTypes, onSave, onCreate, onDelete, onClose, onDirtyChange, onBusyChange, onCreateTaskTypePath, repository }: {
  actual?: ActualBlock; draft: ActualDraft | null; day: { date: string; meta: Pick<DayRead['meta'], 'timezone'> }; taskTypes: TaskType[];
  onSave?: (patch: ActivityCorrection) => Promise<void>;
  onCreate?: (patch: ActivityCorrection & { name: string | null; note: string | null }) => Promise<void>;
  onDelete?: () => Promise<void>; onClose: () => void; onDirtyChange?: (dirty: boolean) => void;
  onBusyChange?: (busy: boolean) => void;
  onCreateTaskTypePath: (path: string) => Promise<TaskType>;
  repository?: ActivityRepository;
}) {
  const zone = day.meta.timezone
  const draftLocal = (minute: number) => `${addDaysIso(day.date, Math.floor(minute / 1440))}T${String(Math.floor(minute % 1440 / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`
  // A selection can outlive its block: the Actual may already be gone from the day
  // while no draft has replaced it. Fall back to the day's start rather than throwing.
  const [observed, setObserved] = useState(actual?.end_at === null ? actual : undefined)
  // Selecting a card opens this editor before the drag commits. Follow the journal
  // until a field is edited so saving a note cannot restore the pre-drag interval.
  const startAt = actual?.start_at ?? draft?.start_at
  const endAt = actual?.end_at ?? draft?.end_at
  const savedStart = useMemo(() => startAt ? activityTimeValue(startAt, zone) : undefined, [startAt, zone])
  const savedEnd = useMemo(() => endAt ? activityTimeValue(endAt, zone) : undefined, [endAt, zone])
  const [startEdit, setStart] = useState<ActivityTimeValue>()
  const [endEdit, setEnd] = useState<ActivityTimeValue>()
  const start = startEdit ?? savedStart ?? { local: draftLocal(draft?.start_minute ?? 0) }
  const end = endEdit ?? savedEnd ?? { local: draftLocal(draft?.end_minute ?? 0) }
  const [name, setName] = useState(actual?.name ?? draft?.name ?? '')
  const [note, setNote] = useState(actual?.note ?? draft?.note ?? '')
  const [pendingPath, setPendingPath] = useState<string>()
  const [type, setType] = useState(actual?.task_type_id ?? draft?.task_type_id ?? 0)
  const [dirty, setDirty] = useState(false), [saving, setSaving] = useState(false), [error, setError] = useState<string | null>(null)
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange])
  useEffect(() => { onBusyChange?.(saving) }, [saving, onBusyChange])
  useEffect(() => () => onBusyChange?.(false), [onBusyChange])
  const running = observed != null
  const readOnly = running && Boolean(actual?.task?.archived_at || actual?.task?.deleted_at)
  return <form aria-label={actual ? 'Edit Actual Block' : 'Add Actual Block'} className={`space-y-4 ${repository ? '' : 'rounded-2xl bg-surface-container-low p-5 dark:bg-dark-surface-container'}`} onSubmit={async e => {
    e.preventDefault()
    if (saving || readOnly || (running && !dirty)) return
    setSaving(true)
    setError(null)
    try {
      const patch = {
        start_at: resolveActivityTime(start, zone),
        task_type_id: pendingPath ? undefined : type || undefined, task_type_path: pendingPath,
        name: name.trim() || null,
        note: running && note.trim() ? note : note.trim() || null,
      }
      if (running) {
        const journal = repository ?? getActivityRepository()
        await saveRunningActual(journal, observed, patch)
        const next = journal.getSnapshot().snapshot?.current
        if (!repository && next?.id === observed.id) setObserved(next)
      } else {
        const interval = { ...patch, end_at: resolveActivityTime(end, zone) }
        if (actual) {
          await onSave?.(interval)
          setStart(undefined)
          setEnd(undefined)
        } else await onCreate?.(interval)
      }
      setDirty(false)
      onDirtyChange?.(false)
      if (running && repository) onClose()
    } catch (cause) { setError(errorMessage(cause, 'Could not save correction')) } finally { setSaving(false) }
  }}>
    {!repository && <div className="flex items-center gap-2"><h2>{running ? 'Current Activity' : actual ? 'Actual Block' : 'New Actual Block'}</h2><ContextualHelp title="Recording time">Recording time does not change Task Completion.</ContextualHelp></div>}
    {!running && actual?.end_at ? <p className="font-mono text-xs">{formatBlockDuration(elapsedMinutes({ start_at: actual.start_at, end_at: actual.end_at }))}</p> : null}
    <p className="text-xs">Reporting Time Zone: {zone}</p>
    <p role="status" className="text-xs text-on-surface-variant dark:text-dark-on-surface-variant">{saving ? 'Saving recorded time…' : dirty ? 'Unsaved changes' : running ? 'Recording continues while you edit.' : actual ? 'Recorded time saved' : 'Choose a time range, then Create block.'}</p>
    <fieldset disabled={saving || readOnly} className="space-y-4">
      <ActivityTimeField label="Start" value={start} onChange={value => { setStart(value); setDirty(true) }} timezone={zone} />
      {!running && <ActivityTimeField label="End" value={end} onChange={value => { setEnd(value); setDirty(true) }} timezone={zone} />}
      <label className="block">Block Name (optional)<input className="mt-1 block w-full rounded-lg border border-outline-variant bg-surface-container-lowest p-2 dark:border-dark-outline-variant dark:bg-dark-surface" maxLength={500} value={name} onChange={e => { setName(e.target.value); setDirty(true) }} /></label>
      <TaskTypePathCombobox
        key={actual?.id ?? "new"} pendingPath={pendingPath} onPendingPath={actual ? undefined : setPendingPath} automatic={!actual && !draft?.task_id} recommendationName={name} recommendationLinkedTaskName={actual?.task?.title} recommendationEnabled={!saving && !actual?.planned_block_id}
        label="Task Type"
        taskTypes={taskTypes}
        valueTaskTypeId={type || null}
        onSelectTaskTypeId={(id) => { setType(id ?? 0); setDirty(true) }}
        onCreateTaskTypePath={onCreateTaskTypePath}
      />
      <label className="block">{running ? 'Supporting Note' : 'Note'}<textarea className="mt-1 block w-full rounded-lg border border-outline-variant bg-surface-container-lowest p-2 dark:border-dark-outline-variant dark:bg-dark-surface" value={note} onChange={e => { setNote(e.target.value); setDirty(true) }} /></label>
      {actual?.task ? <p>Task: {actual.task.title}</p> : null}
    </fieldset>
    {readOnly && <p>This Actual Block is linked to {actual?.task?.deleted_at ? 'a Task in Trash' : 'an archived Task'} and is read-only.</p>}
    {error ? <p role="alert" className="text-error">{error} Your changes are kept.</p> : null}
    <div className="flex flex-wrap items-center justify-end gap-2">
      {!running && actual && onDelete ? <button type="button" disabled={saving} className="mr-auto min-h-11 px-3 text-error" onClick={async () => {
        if (!window.confirm('Delete this Actual Block and leave its time unrecorded?')) return
        setSaving(true)
        try { await onDelete(); setDirty(false); onDirtyChange?.(false) } catch (cause) { setError(String(cause)) } finally { setSaving(false) }
      }}>Delete</button> : null}
      <button type="button" disabled={saving} className="min-h-11 px-3" onClick={onClose}>Cancel</button>
      <button className="min-h-11 rounded-lg bg-accent px-4 text-on-accent disabled:opacity-40 dark:bg-accent-dark dark:text-on-accent-dark" disabled={saving || readOnly || (running && !dirty)}>{actual ? 'Save changes' : 'Create block'}</button>
    </div>
  </form>
}
