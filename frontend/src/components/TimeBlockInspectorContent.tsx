import { BlockTimeFields } from './BlockTimeFields'
import { formatBlockMinute, sameBlockTime, type BlockTimePatch, type BlockTimeRange } from './BlockTimeFieldsRange'
import { formatBlockDuration } from '../lib/duration'
import { ActivityActualEditor } from '../features/activity/ActivityActualEditor'
import { type ActivityCorrection } from '../features/activity/activityRepository'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api, type ActualBlock, type BlockDraftPlacement, type DayRead, type TaskType, type TimeBlock } from '../lib/api'
import { calendarIsoDateInTimeZone, formatMinuteLabel24, minuteInTimeZone, zonedLocalDateTimeToIso } from '../lib/time'
import { TaskTypePathCombobox } from './TaskTypePathCombobox'
import { Link } from 'react-router-dom'
import { errorMessage } from '../lib/errors'
import { GoogleEventMove } from '../features/calendar/GoogleEventMove'

export type TimeBlockInspectorVariant = 'rail' | 'sheet'

const TEXT_DEBOUNCE_MS = 450

export function TimeBlockInspectorContent(props: Parameters<typeof PlannedBlockInspector>[0] & { unavailableActual?: ActualBlock }) {
  if (props.unavailableActual || (props.block?.lane ?? props.draft?.lane) === 'actual') return <ActivityActualEditor
    actual={props.unavailableActual ?? props.day.actual_blocks.find(p => p.actual_block.id === props.block?.id)?.actual_block}
    unavailable={!!props.unavailableActual}
    draft={props.draft} day={props.day} taskTypes={props.taskTypes} onSave={props.onSave} onCreate={props.onCreateFromDraft}
    onDelete={props.onDelete} onClose={props.onClose} onDirtyChange={props.onDirtyChange}
    onBusyChange={props.onBusyChange}
    onCreateTaskTypePath={props.onCreateTaskTypePath} />
  return <PlannedBlockInspector {...props} />
}

function LinkedActual({ id, start, zone, disabled, open }: {
  id: number; start?: string; zone: string; disabled: boolean; open?: (id: number, date: string) => void
}) {
  // Older planners without a journal only load recordings on the displayed Day.
  const [lookup, setLookup] = useState<string | null>()
  useEffect(() => {
    if (start) return
    let active = true
    void api.getActualBlock(id).then(record => {
      if (active) setLookup(record.start_at)
    }).catch(() => { if (active) setLookup(null) })
    return () => { active = false }
  }, [id, start])
  const instant = start ?? lookup
  if (!instant) return <span role="status">{lookup === null ? 'Recording unavailable. Refresh Day to check again.' : 'Finding recording…'}</span>
  const date = calendarIsoDateInTimeZone(instant, zone)
  return <button className="min-h-8 text-xs underline" type="button" disabled={disabled} onClick={() => open?.(id, date)}>
    Open Actual · {date} · {formatMinuteLabel24(minuteInTimeZone(instant, zone))}
  </button>
}

function PlannedBlockInspector({
  block,
  day,
  draft,
  taskTypes,
  variant,
  onClose,
  onSave,
  onCreateFromDraft,
  onDelete,
  onRecordActualAsPlanned,
  onStartTracking,
  tracking = false,
  onOpenActual,
  recordings,
  onCreateTaskTypePath,
  onDirtyChange,
  onBusyChange,
  onCalendarChanged,
}: {
  block: TimeBlock | null
  draft: BlockDraftPlacement | null
  day: DayRead
  taskTypes: TaskType[]
  variant: TimeBlockInspectorVariant
  onClose: () => void
  onSave: (patch: ActivityCorrection & { start_minute?: number; end_minute?: number }) => Promise<void>
  onCreateFromDraft?: (payload: ActivityCorrection & { name: string | null; note: string | null }) => Promise<void>
  onDelete: () => Promise<void>
  onRecordActualAsPlanned?: () => Promise<void>
  onStartTracking?: () => Promise<void>
  tracking?: boolean
  onOpenActual?: (id: number, date: string) => void
  recordings?: ActualBlock[]
  onCreateTaskTypePath: (path: string) => Promise<TaskType>
  onDirtyChange?: (dirty: boolean) => void
  onBusyChange?: (busy: boolean) => void
  onCalendarChanged?: (message?: string) => void
}) {
  const [pendingPath, setPendingPath] = useState<string>()
  const [taskTypeEdit, setTaskTypeEdit] = useState<number | null>(null)
  const taskTypeId = pendingPath ? 0 : taskTypeEdit ?? block?.task_type_id ?? draft?.task_type_id ?? 0
  const availableTypes = useMemo(() => block && !taskTypes.some(type => type.id === block.task_type_id)
    ? [...taskTypes, block.task_type] : taskTypes, [block, taskTypes])
  const [nameEdit, setNameEdit] = useState<string | null>(null)
  const name = nameEdit ?? block?.name ?? ''
  const [linkedTask, setLinkedTask] = useState<{ id: number; title: string } | null>(null)
  const linkedTaskName = linkedTask?.id === draft?.task_id ? linkedTask?.title : undefined
  useEffect(() => {
    if (!draft?.task_id) return
    let active = true
    void api.listBattleTasks('active').then(reply => { const task = reply.items.find(row => row.id === draft.task_id); if (active && task) setLinkedTask({ id: task.id, title: task.title }) }).catch(() => {})
    return () => { active = false }
  }, [draft?.task_id])
  const [noteEdit, setNoteEdit] = useState<string | null>(null)
  const note = noteEdit ?? block?.note ?? ''
  const [saving, setSaving] = useState(false)
  const [timesDirty, setTimesDirty] = useState(false)
  const pendingMutation = useRef<Promise<unknown> | null>(null)
  const currentBlock = useRef(block)
  useLayoutEffect(() => { currentBlock.current = block }, [block])
  const mutate = useCallback(<T,>(action: () => Promise<T>) => {
    const previous = pendingMutation.current
    const run = async () => action()
    const pending = previous ? previous.then(run, run) : run()
    pendingMutation.current = pending
    setSaving(true)
    const finish = () => {
      if (pendingMutation.current !== pending) return
      pendingMutation.current = null
      setSaving(false)
    }
    void pending.then(finish, finish)
    return pending
  }, [])
  const [saveError, setSaveError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  useLayoutEffect(() => { onBusyChange?.(saving) }, [saving, onBusyChange])
  useLayoutEffect(() => () => onBusyChange?.(false), [onBusyChange])
  const [clock, setClock] = useState(Date.now)
  useEffect(() => { const timer = setInterval(() => setClock(Date.now()), 1000); return () => clearInterval(timer) }, [])
  const recordingTiming = useMemo(() => {
    if (!block || block.lane !== 'planned') return { available: false, underway: false }
    if (block.start_at && block.end_at) return { available: clock > Date.parse(block.start_at), underway: clock < Date.parse(block.end_at) }
    try {
      const base = new Date(`${day.date}T00:00:00Z`)
      const instant = (minute: number) => {
        const local = new Date(base.getTime() + minute * 60000).toISOString().slice(0, 16)
        return Date.parse(zonedLocalDateTimeToIso(local, day.meta.timezone, 'earlier'))
      }
      return { available: clock > instant(block.start_minute), underway: clock < instant(block.end_minute) }
    } catch { return { available: false, underway: false } }
  }, [block, day.date, day.meta.timezone, clock])

  const isCreateMode = draft != null && block == null
  const isNameEditable = !block?.google_calendar
  const noteDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const nameDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const draftCreateAttemptedRef = useRef(false)
  const editedFieldsRef = useRef<{ name: string | null; note: string | null }>({ name: null, note: null })
  const submittedText = useRef<{ name: string | null; note: string | null }>({ name: null, note: null })
  const savedText = useRef({ name: block?.name?.trim() || null, note: block?.note?.trim() || null })

  const clearNoteDebounce = useCallback(() => {
    if (noteDebounceRef.current) {
      clearTimeout(noteDebounceRef.current)
      noteDebounceRef.current = null
    }
  }, [])

  const clearNameDebounce = useCallback(() => {
    if (nameDebounceRef.current) {
      clearTimeout(nameDebounceRef.current)
      nameDebounceRef.current = null
    }
  }, [])

  useLayoutEffect(() => { savedText.current.name = block?.name?.trim() || null }, [block?.name])
  useLayoutEffect(() => { savedText.current.note = block?.note?.trim() || null }, [block?.note])

  const dirty = useMemo(() => {
    if (isCreateMode) {
      return taskTypeId !== 0 || !!pendingPath || !!draft.task_id || name.trim() !== '' || note.trim() !== ''
    }
    if (block) {
      const newNote = note.trim() || null
      const oldNote = (block.note ?? '').trim() || null
      const newName = name.trim() || null
      const oldName = (block.name ?? '').trim() || null
      return taskTypeId !== block.task_type_id || newName !== oldName || newNote !== oldNote
    }
    return false
  }, [block, draft, isCreateMode, name, note, pendingPath, taskTypeId])

  useLayoutEffect(() => {
    onDirtyChange?.(dirty || timesDirty || saving || !!saveError)
  }, [dirty, timesDirty, saving, saveError, onDirtyChange])

  const canSaveCreate =
    isCreateMode &&
    (isNameEditable || (taskTypeId > 0 && taskTypes.some((t) => t.id === taskTypeId))) &&
    !!onCreateFromDraft

  const releaseText = useCallback((field: 'name' | 'note', value: string) => {
    if (editedFieldsRef.current[field] !== value) return
    editedFieldsRef.current[field] = null
    const update = field === 'name' ? setNameEdit : setNoteEdit
    update(current => current === value ? null : current)
  }, [])

  const saveText = useCallback(async (field: 'name' | 'note', value: string) => {
    if (!block || (field === 'name' && !isNameEditable)) return true
    if (editedFieldsRef.current[field] !== value || submittedText.current[field] === value) return true
    const next = value.trim() || null
    submittedText.current[field] = value
    try {
      await mutate(async () => {
        if (savedText.current[field] !== next) {
          await onSave({ [field]: next })
          savedText.current[field] = next
        }
        releaseText(field, value)
      })
      return true
    } catch (cause) {
      if (submittedText.current[field] === value) submittedText.current[field] = null
      setSaveError(errorMessage(cause, 'Could not save the block.'))
      return false
    }
  }, [block, isNameEditable, mutate, onSave, releaseText])

  const selectTaskType = useCallback((nextTaskTypeId: number) => {
    if (nextTaskTypeId === taskTypeId) return
    setTaskTypeEdit(nextTaskTypeId)
    if (!block || isCreateMode || saveError || nextTaskTypeId < 1) return
    void mutate(() => onSave({ task_type_id: nextTaskTypeId }))
      .then(() => setTaskTypeEdit(current => current === nextTaskTypeId ? null : current))
      .catch(cause => setSaveError(errorMessage(cause, 'Could not save the Task Type.')))
  }, [block, isCreateMode, saveError, taskTypeId, onSave, mutate])

  useEffect(() => {
    if (!block || isCreateMode || saveError || editedFieldsRef.current.note === null) return
    clearNoteDebounce()
    noteDebounceRef.current = setTimeout(() => {
      noteDebounceRef.current = null
      void saveText('note', note)
    }, TEXT_DEBOUNCE_MS)
    return () => clearNoteDebounce()
  }, [note, block, isCreateMode, saveError, saveText, clearNoteDebounce])

  useEffect(() => {
    if (!block || isCreateMode || !isNameEditable || saveError || editedFieldsRef.current.name === null) return
    clearNameDebounce()
    nameDebounceRef.current = setTimeout(() => {
      nameDebounceRef.current = null
      void saveText('name', name)
    }, TEXT_DEBOUNCE_MS)
    return () => clearNameDebounce()
  }, [name, block, isCreateMode, isNameEditable, saveError, saveText, clearNameDebounce])

  const createBlock = useCallback(async () => {
    if (!canSaveCreate || !onCreateFromDraft || draftCreateAttemptedRef.current) return
    draftCreateAttemptedRef.current = true
    setSaveError(null)
    try {
      await mutate(() => onCreateFromDraft({
        ...(taskTypeId ? { task_type_id: taskTypeId } : { task_type_path: pendingPath }),
        name: name.trim() || null, note: note.trim() || null,
      }))
      // Only release the submitted values. Later typing stays in this editor
      // and follows the normal autosave path once the block has an ID.
      releaseText('name', name)
      releaseText('note', note)
      setTaskTypeEdit(null)
      setPendingPath(undefined)
    } catch (cause) {
      draftCreateAttemptedRef.current = false
      setSaveError(errorMessage(cause, 'Could not create the block.'))
    }
  }, [canSaveCreate, onCreateFromDraft, taskTypeId, pendingPath, name, note, mutate, releaseText])

  useEffect(() => {
    if (saveError || !isCreateMode || taskTypeId < 1 || !taskTypes.some(type => type.id === taskTypeId)) return
    // eslint-disable-next-line react-hooks/set-state-in-effect -- A placement can arrive with a Task Type already selected.
    void createBlock()
  }, [isCreateMode, taskTypeId, taskTypes, createBlock, saveError])

  const flushNoteNow = useCallback(async () => {
    clearNoteDebounce()
    return saveText('note', note)
  }, [clearNoteDebounce, note, saveText])

  const flushNameNow = useCallback(async () => {
    clearNameDebounce()
    return saveText('name', name)
  }, [clearNameDebounce, name, saveText])

  const flushTextNow = useCallback(async () => {
    return (await Promise.all([flushNameNow(), flushNoteNow()])).every(Boolean)
  }, [flushNameNow, flushNoteNow])

  const handleActualAction = useCallback(async (action: () => Promise<void>) => {
    if (pendingMutation.current || timesDirty || saveError || !await flushTextNow() || pendingMutation.current) return
    setActionError(null)
    try {
      await mutate(action)
    } catch (cause) {
      setActionError(errorMessage(cause, 'Could not update the activity.'))
    }
  }, [flushTextNow, mutate, saveError, timesDirty])

  const handleDelete = useCallback(async () => {
    if (pendingMutation.current || timesDirty || saveError || !window.confirm('Permanently delete this time block? This cannot be undone.')) return
    if (!await flushTextNow() || pendingMutation.current) return
    try {
      await mutate(onDelete)
      onClose()
    } catch {
      /* parent shows error */
    }
  }, [flushTextNow, mutate, onDelete, onClose, saveError, timesDirty])

  const saveTimes = (
    patch: BlockTimePatch,
    expected: BlockTimeRange,
    undo: boolean,
  ) => mutate(async () => {
    const current = undo
      ? (await api.getDay(day.date)).time_blocks.find(item => item.id === block?.id && item.lane === 'planned')
      : currentBlock.current
    if (!current || current.google_calendar || !sameBlockTime(expected, current)) {
      throw new Error('The saved times changed. Review the latest times before editing.')
    }
    // Exact intervals travel as a pair. A minute edit only owns the edges that changed.
    await onSave('start_at' in patch ? patch : {
      ...(patch.start_minute !== expected.start_minute && { start_minute: patch.start_minute }),
      ...(patch.end_minute !== expected.end_minute && { end_minute: patch.end_minute }),
    })
  })

  if (!block && !draft) return null

  const startMinute = block?.start_minute ?? draft!.start_minute
  const endMinute = block?.end_minute ?? draft!.end_minute

  const durationLabel = formatBlockDuration(block?.duration_minutes ?? endMinute - startMinute)

  return (
    <div className={`flex flex-col gap-3 p-3 sm:p-4 ${variant === 'sheet' ? 'rounded-2xl bg-surface-container-lowest dark:bg-dark-surface-container-lowest' : ''}`}>
      <div className="flex items-center gap-2">
        <h2
          id="block-panel-title"
          className="inline-flex items-center gap-1.5 rounded-full border border-planned-border bg-planned-surface px-2.5 py-1 text-xs font-medium text-planned"
        >
          {isCreateMode ? 'New block' : 'Planned'}
        </h2>
        <div className="ml-auto flex items-center gap-2">
          {(!isCreateMode || saving) && <p role="status" className="text-xs text-on-surface-variant dark:text-dark-on-surface-variant">
            {saving ? 'Saving…' : saveError ? 'Changes not saved' : dirty || timesDirty ? 'Unsaved changes' : 'Saved'}
          </p>}
          <button
            type="button"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-surface-container dark:text-dark-on-surface-variant dark:hover:bg-dark-surface-container"
            aria-label="Close"
            disabled={saving}
            onClick={() => onClose()}
          >
            <span className="material-symbols-outlined text-[20px]" aria-hidden>
              close
            </span>
          </button>
        </div>
      </div>

      {saveError && <div role="alert" className="text-sm text-error">{saveError} Your changes are kept. <button type="button" disabled={saving} className="min-h-11 underline" onClick={async () => {
        if (pendingMutation.current) return
        if (isCreateMode) return createBlock()
        clearNameDebounce()
        clearNoteDebounce()
        try {
          const noteValue = note.trim() || null
          const nameValue = name.trim() || null
          const patch = {
            ...(taskTypeId !== block?.task_type_id ? { task_type_id: taskTypeId } : {}),
            ...(isNameEditable && nameValue !== savedText.current.name ? { name: nameValue } : {}),
            ...(noteValue !== savedText.current.note ? { note: noteValue } : {}),
          }
          if (Object.keys(patch).length) await mutate(() => onSave(patch))
          if ('task_type_id' in patch) setTaskTypeEdit(current => current === taskTypeId ? null : current)
          if ('name' in patch) savedText.current.name = nameValue
          if ('note' in patch) savedText.current.note = noteValue
          releaseText('name', name)
          releaseText('note', note)
          setSaveError(null)
        }
        catch (cause) { setSaveError(errorMessage(cause, 'Could not save the block.')) }
      }}>Retry save</button></div>}
      {actionError && <p role="alert" className="text-sm text-error dark:text-error-container">{actionError}</p>}

      {isNameEditable ? (
        <div>
          <label htmlFor="block-name" className="mb-1 block text-xs font-medium text-on-surface-variant dark:text-dark-on-surface-variant">
            Name
          </label>
          <input
            id="block-name"
            type="text"
            maxLength={500}
            className="min-h-10 w-full rounded-lg border border-outline-variant/60 bg-surface px-2.5 text-sm font-semibold text-on-surface outline-none focus:border-primary focus:ring-1 focus:ring-primary dark:border-dark-outline-variant dark:bg-dark-surface dark:text-dark-on-surface"
            placeholder="Optional"
            value={name}
            onChange={(event) => {
              editedFieldsRef.current.name = event.target.value
              submittedText.current.name = null
              setNameEdit(event.target.value)
            }}
            onBlur={() => { if (!saveError) void flushNameNow() }}
          />
        </div>
      ) : <p className="text-sm font-semibold">{block?.name}</p>}

      {block && !block.google_calendar
        ? <BlockTimeFields block={block} day={{ date: day.date, timezone: day.meta.timezone }} onSave={saveTimes} onDirtyChange={setTimesDirty} />
        : <p className="flex justify-between gap-2 text-sm tabular-nums">
          <span>{formatBlockMinute(startMinute)} – {formatBlockMinute(endMinute)}</span>
          <strong>{durationLabel}</strong>
        </p>}
      {block?.google_calendar && <p className="text-xs text-on-surface-variant dark:text-dark-on-surface-variant">
        Google Calendar {block.google_calendar.url && <a className="underline" href={block.google_calendar.url} target="_blank" rel="noreferrer">Open source event</a>}
      </p>}
      {block?.google_calendar && onCalendarChanged && <GoogleEventMove block={block} zone={day.meta.timezone} onChanged={onCalendarChanged} />}

      {(onStartTracking || tracking) && block && <button type="button" disabled={saving || timesDirty || !!saveError || tracking || !onStartTracking}
        className="flex min-h-11 items-center justify-center gap-2 rounded-lg bg-done px-3 text-sm font-semibold text-on-done disabled:opacity-50 dark:bg-done-dark dark:text-on-done-dark"
        onClick={() => { if (onStartTracking) void handleActualAction(onStartTracking) }}>
        <span className="material-symbols-outlined text-[20px]" aria-hidden>{tracking ? 'radio_button_checked' : 'play_arrow'}</span>
        {tracking ? 'Tracking this block' : 'Start tracking'}
      </button>}

      {(block?.task || draft?.task_id) && <div className="flex flex-wrap items-baseline justify-between gap-x-2 text-sm">
        <span className="text-xs text-on-surface-variant dark:text-dark-on-surface-variant">Task</span>
        {block?.task
          ? <Link className="min-w-0 break-words text-planned underline" to={`/battle-plan?task=${block.task.id}`}>{block.task.title}</Link>
          : <span>{linkedTaskName ?? 'Selected from Ready to Plan'}</span>}
      </div>}

      {/* Task type */}
      <fieldset className="min-w-0" disabled={isCreateMode && saving}>
        <TaskTypePathCombobox
          pendingPath={pendingPath} onPendingPath={isCreateMode ? setPendingPath : undefined} automatic={isCreateMode && !draft?.task_id} recommendationName={name} recommendationLinkedTaskName={block?.task?.title ?? linkedTaskName}
          label="Task type"
          taskTypes={availableTypes}
          valueTaskTypeId={taskTypeId}
          onSelectTaskTypeId={(nextTaskTypeId) => {
            if (nextTaskTypeId !== null) selectTaskType(nextTaskTypeId)
          }}
          onCreateTaskTypePath={onCreateTaskTypePath}
        />
      </fieldset>

      {!!block?.actual_block_ids?.length && <div className="grid gap-1 text-sm">
        <p className="flex justify-between gap-2"><span className="text-xs text-on-surface-variant dark:text-dark-on-surface-variant">Recorded</span>
          <span className="font-medium text-actual">{formatBlockDuration(block.actual_duration_minutes ?? 0)}</span></p>
        <div className="flex flex-wrap gap-x-3">
          {block.actual_block_ids.map(id => <LinkedActual key={id} id={id} disabled={saving} open={onOpenActual}
            start={day.actual_blocks.find(p => p.actual_block.id === id)?.actual_block.start_at
              ?? recordings?.find(record => record.id === id)?.start_at}
            zone={day.meta.timezone} />)}
        </div>
      </div>}

      <div>
        <label htmlFor="block-note" className="mb-1 block text-xs font-medium text-on-surface-variant dark:text-dark-on-surface-variant">
          Note
        </label>
        <textarea
          id="block-note"
          rows={2}
          className="min-h-14 w-full rounded-lg border border-outline-variant/60 bg-surface px-2.5 py-2 text-sm text-on-surface outline-none focus:border-primary focus:ring-1 focus:ring-primary dark:border-dark-outline-variant dark:bg-dark-surface dark:text-dark-on-surface"
          placeholder="Optional"
          value={note}
          onChange={(e) => {
            editedFieldsRef.current.note = e.target.value
            submittedText.current.note = null
            setNoteEdit(e.target.value)
          }}
          onBlur={() => { if (!saveError) void flushNoteNow() }}
        />
      </div>

      {onRecordActualAsPlanned && block && (
        <section aria-label="Actual time actions" className="grid gap-1">
          <button type="button" disabled={saving || timesDirty || !!saveError || !recordingTiming.available} onClick={() => void handleActualAction(onRecordActualAsPlanned)}
            className="min-h-10 rounded-lg border border-outline-variant/60 px-2 text-sm font-medium disabled:opacity-40">{recordingTiming.underway ? 'Record Actual until now' : 'Record Actual as planned'}</button>
          {!recordingTiming.available && <p className="text-xs text-on-surface-variant dark:text-dark-on-surface-variant">Available after this block starts.</p>}
        </section>
      )}

      {/* Action row */}
      <div className="mt-auto flex shrink-0 items-center">
        {!isCreateMode && (
          <button
            type="button"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-error transition-colors hover:bg-error-container/15"
            aria-label={block?.google_calendar && !block.google_calendar.frozen ? 'Leave this meeting out' : 'Delete'}
            disabled={saving || timesDirty || !!saveError}
            title={block?.google_calendar && !block.google_calendar.frozen ? 'Leave this meeting out' : 'Delete'}
            onClick={() => { if (!block?.google_calendar || block.google_calendar.frozen || window.confirm('Leave this meeting out of your plan? The Google event stays unchanged.')) void handleDelete() }}
          >
            <span className="material-symbols-outlined text-[20px]" aria-hidden>
              delete
            </span>
          </button>
        )}
        <div className="flex-1" />
        {isCreateMode && isNameEditable && taskTypeId === 0 && !saveError ? (
          <button
            type="button"
            disabled={!canSaveCreate || saving}
            className="rounded-xl bg-primary px-4 py-2.5 text-sm font-medium text-on-primary disabled:opacity-40"
            onClick={() => void createBlock()}
          >
            Create block
          </button>
        ) : null}
      </div>
    </div>
  )
}
