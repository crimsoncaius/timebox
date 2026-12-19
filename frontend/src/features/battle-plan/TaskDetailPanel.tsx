import { ContextualHelp } from '../../components/ContextualHelp'
import { SubtaskTitle } from './SubtaskTitle'
import { getActivityRepository } from '../activity/activityRepository'
import { ChangeHistory } from '../assistant/ChangeHistory'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  formatPlannedDate,
  isoToZonedLocal,
  orderedPlannedDates,
  plannedDateSummary,
  PRIORITY_LEVELS,
  STATUS_LABELS,
  TASK_STATUSES,
  taskColumn,
  taskColumnChange,
} from '../../lib/battlePlan'
import type {
  BattleTask,
  BattleTaskWrite,
  PriorityLevel,
  Project,
  TaskStatus,
  TaskType,
} from '../../lib/api'
import { ReadinessFailureNotice } from '../readiness/ReadinessFailureNotice'
import { TaskTypePathCombobox } from '../../components/TaskTypePathCombobox'
import { calendarIsoDateInTimeZone, zonedLocalToIso } from '../../lib/time'
import { errorMessage } from '../../lib/errors'
import { TaskScheduleEditor } from './TaskScheduleEditor'

type TaskDraft = {
  title: string
  description: string
  status: TaskStatus
  locationId: string
  urgency: PriorityLevel | null
  importance: PriorityLevel | null
  taskTypeId: string
  deadline: string
  reminder: string
}

function draftFromTask(task: BattleTask, timezone: string): TaskDraft {
  const reminderExpired = task.reminder_at && !task.reminder_delivered_at
    && (Boolean(task.reminder_skipped_at) || Date.parse(task.reminder_at) + 30 * 60_000 < Date.now())
  return {
    title: task.title,
    description: task.description,
    status: taskColumn(task),
    locationId: task.project_id?.toString() ?? '',
    urgency: task.urgency,
    importance: task.importance,
    taskTypeId: task.task_type_id?.toString() ?? '',
    deadline: task.deadline_at ? isoToZonedLocal(task.deadline_at, timezone) : task.deadline_date ?? '',
    reminder: reminderExpired ? '' : isoToZonedLocal(task.reminder_at, timezone),
  }
}

export function TaskDetailPanel({
  task,
  readinessPending,
  error,
  projects,
  taskTypes,
  timezone,
  serverNowIso,
  onClose,
  onPatch,
  onRename,
  onSetCompletion,
  onSetSubtaskChecked,
  onAddSubtask,
  onTrash,
  onCreateTaskTypePath,
}: {
  task: BattleTask
  readinessPending: boolean
  error?: string | null
  projects: Project[]
  taskTypes: TaskType[]
  timezone: string
  serverNowIso: string
  onClose: () => void
  onRename?: (title: string, expected: string) => Promise<void>
  onPatch: (id: number, patch: Partial<BattleTaskWrite>) => Promise<void>
  onSetCompletion: (id: number, completed: boolean) => Promise<void>
  onSetSubtaskChecked: (id: number, checked: boolean) => Promise<void>
  onAddSubtask: (parentId: number, title: string) => Promise<void>
  onTrash: (id: number) => Promise<void>
  onCreateTaskTypePath: (path: string) => Promise<TaskType>
}) {
  const original = useRef(task).current
  const initialDraftRef = useRef<TaskDraft>(draftFromTask(task, timezone))
  const initialDraft = initialDraftRef.current
  const [draft, setDraft] = useState<TaskDraft>(initialDraft)
  const [subtaskTitle, setSubtaskTitle] = useState('')
  const [isAddingSubtask, setIsAddingSubtask] = useState(false)
  const [reminderSaveError, setReminderSaveError] = useState<string | null>(null)
  const [trackingError, setTrackingError] = useState<string | null>(null)
  const [isSaving, setIsSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [showAllPlannedDates, setShowAllPlannedDates] = useState(false)
  const [showHistory, setShowHistory] = useState(false)
  const dialogRef = useRef<HTMLElement>(null)
  const titleRef = useRef<HTMLInputElement>(null)
  const previousFocusRef = useRef<HTMLElement | null>(
    typeof document === 'undefined' ? null : document.activeElement as HTMLElement | null,
  )
  const today = calendarIsoDateInTimeZone(serverNowIso, timezone)
  const plannedDates = orderedPlannedDates(task.planned_dates, today)
  const visiblePlannedDates = showAllPlannedDates ? plannedDates : plannedDates.slice(0, 5)

  const setDraftField = <Key extends keyof TaskDraft>(key: Key, value: TaskDraft[Key]) => {
    setReminderSaveError(null)
    setDraft((current) => ({ ...current, [key]: value }))
  }

  const isDirty = JSON.stringify(draft) !== JSON.stringify(initialDraft)
  const reminderChanged = draft.reminder !== initialDraft.reminder
  const reminderInstant = reminderChanged && draft.reminder.includes('T') ? zonedLocalToIso(draft.reminder, timezone) : ''
  const reminderError = reminderChanged && draft.reminder
    ? !reminderInstant ? 'Choose a reminder time' : Date.parse(reminderInstant) <= Date.now() ? 'Reminder must be in the future' : null
    : null
  const canSave = !reminderError && isDirty && !isSaving && Boolean(draft.title.trim())

  const requestClose = useCallback(() => {
    if (isSaving) return
    if (isDirty && !window.confirm('Discard your unsaved changes?')) return
    onClose()
  }, [isDirty, isSaving, onClose])

  useEffect(() => {
    const firstControl = titleRef.current ?? dialogRef.current?.querySelector('button')
    firstControl?.focus()
    const previousFocus = previousFocusRef.current
    return () => previousFocus?.focus()
  }, [])

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        requestClose()
        return
      }
      if (event.key !== 'Tab') return

      const focusable = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(
        'button, input, textarea, select, summary, a[href], [tabindex]',
      ) ?? []).filter((control) => {
        const closedSection = control.closest('details:not([open])')
        return !control.matches(':disabled, [tabindex="-1"]') && (!closedSection || closedSection.firstElementChild === control)
      })
      if (focusable.length === 0) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [requestClose])

  const save = async () => {
    if (!canSave) return
    const invalid = Array.from(dialogRef.current?.querySelectorAll<HTMLInputElement>('input') ?? []).find(input => !input.checkValidity())
    if (invalid) {
      const schedule = invalid.closest('details')
      if (schedule) schedule.open = true
      invalid.reportValidity()
      invalid.focus()
      return
    }
    if (reminderInstant && Date.parse(reminderInstant) <= Date.now()) {
      setReminderSaveError('Reminder must be in the future')
      return
    }
    setIsSaving(true)
    setSaveError(null)
    try {
      if (onRename && draft.title !== initialDraft.title &&
          JSON.stringify({ ...draft, title: initialDraft.title }) === JSON.stringify(initialDraft)) {
        await onRename(draft.title.trim(), initialDraft.title)
        onClose()
        return
      }
      if (onRename) {
        const latest = draftFromTask(task, timezone)
        for (const key of Object.keys(initialDraft) as (keyof TaskDraft)[]) {
          if (draft[key] !== initialDraft[key] && latest[key] !== initialDraft[key])
            throw Error('This field changed. Reopen this Task before saving.')
        }
      }
      if (task.status === 'completed' && draft.status !== 'completed') {
        await onSetCompletion(task.id, false)
      }
      const changes: Partial<BattleTaskWrite> = {
        title: draft.title.trim(),
        description: draft.description,
        ...(draft.status !== taskColumn(task) && draft.status !== 'completed' ? taskColumnChange(draft.status) : {}),
        project_id: draft.locationId ? Number(draft.locationId) : null,
        ...(draft.taskTypeId === initialDraft.taskTypeId ? {} : { task_type_id: draft.taskTypeId ? Number(draft.taskTypeId) : null }),
        urgency: draft.urgency,
        importance: draft.importance,
        ...(draft.deadline === initialDraft.deadline ? { deadline_date: task.deadline_date, deadline_at: task.deadline_at }
          : draft.deadline.includes('T') ? { deadline_date: null, deadline_at: zonedLocalToIso(draft.deadline, timezone) }
          : { deadline_date: draft.deadline || null, deadline_at: null }),
        reminder_at: reminderChanged ? reminderInstant || null : task.reminder_at,
      }
      if (onRename) {
        for (const key of Object.keys(changes) as (keyof BattleTaskWrite)[])
          if (key !== 'task_type_path' && changes[key] === original[key]) delete changes[key]
        if (draft.status === initialDraft.status) { delete changes.status; delete changes.is_blocked }
      }
      await onPatch(task.id,changes)
      if (task.status !== 'completed' && draft.status === 'completed') {
        await onSetCompletion(task.id, true)
      }
      onClose()
    } catch (cause) {
      setSaveError(errorMessage(cause, 'Could not save your task.'))
    } finally {
      setIsSaving(false)
    }
  }

  const confirmTrash = async (item: BattleTask) => {
    if (!window.confirm(`Move “${item.title}” to Trash?`)) return
    await onTrash(item.id)
  }

  const closeButton = (
    <button
      type="button"
      aria-label="Close task details"
      disabled={isSaving}
      onClick={requestClose}
      className="rounded-full p-1.5 leading-none text-[var(--task-detail-secondary)] transition-colors duration-120 ease-out hover:text-[var(--task-detail-primary)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)]"
    >
      <span className="material-symbols-outlined text-[20px]" aria-hidden>close</span>
    </button>
  )

  if (task.status === 'completed') {
    return (
      <div className="fixed inset-0 z-80 flex items-center justify-center bg-black/45 p-3 sm:p-6" onMouseDown={(event) => { if (event.target === event.currentTarget) requestClose() }}>
        <section ref={dialogRef} role="dialog" aria-modal="true" aria-label="Task details" className="flex max-h-full w-full max-w-2xl flex-col overflow-hidden rounded-2xl bg-surface shadow-2xl">
          <header className="flex items-center justify-between gap-4 border-b border-outline-variant/60 px-4 py-2 sm:px-5">
            <span className="text-sm font-medium text-actual">Completed Task</span>
            {closeButton}
          </header>
          <div className="min-h-0 overflow-y-auto overscroll-contain p-4 sm:p-5">
            <h2 className="wrap-anywhere font-headline text-2xl font-medium">{task.title}</h2>
            {task.description ? <p className="mt-3 whitespace-pre-wrap wrap-anywhere text-sm text-on-surface-variant">{task.description}</p> : null}
            {task.subtasks.length ? (
              <section className="mt-5" aria-label="Subtasks">
                <h3 className="text-sm font-medium">Subtasks</h3>
                <div className="mt-2 space-y-1">{task.subtasks.map((item) => <p key={item.id} className="rounded-lg bg-surface-container-low px-3 py-2 text-sm">{item.checked ? '✓' : '○'} {item.title}</p>)}</div>
              </section>
            ) : null}
            {plannedDates.length ? <section className="mt-5"><h3 className="text-sm font-medium">Planned Dates</h3><div className="mt-2 flex flex-wrap gap-2">{plannedDates.map((value) => <Link key={value} to={`/day/${value}`} className="rounded-lg bg-surface-container-low px-3 py-2 text-sm">{formatPlannedDate(value, today)}</Link>)}</div></section> : null}
          </div>
          <footer className="flex flex-wrap items-center justify-end gap-3 border-t border-outline-variant/60 px-4 py-2 sm:px-5">
            {error ? <p role="alert" className="mr-auto text-sm text-error dark:text-red-300">{error}</p> : null}
            <button type="button" disabled={isSaving} onClick={async () => {
              setIsSaving(true)
              try {
                await onSetCompletion(task.id, false)
              } catch {
                // The page displays the request error.
              } finally {
                setIsSaving(false)
              }
            }} className="min-h-10 rounded-lg bg-accent px-4 text-sm font-medium text-on-accent disabled:opacity-50 dark:bg-accent-dark dark:text-on-accent-dark">Reopen Task</button>
          </footer>
        </section>
      </div>
    )
  }

  return (
    <div
      className="fixed inset-0 z-80 flex items-center justify-center bg-black/45 p-3 sm:p-6"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) requestClose()
      }}
    >
      <section
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Task details"
        className="task-detail-dialog flex max-h-[min(45rem,100%)] w-full max-w-[55rem] flex-col overflow-hidden rounded-2xl border border-[var(--task-detail-border)] bg-[var(--task-detail-dialog)] font-body text-[var(--task-detail-primary)] shadow-[var(--task-detail-shadow)]"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--task-detail-divider)] px-4 py-2 sm:px-5">
          <p className="flex min-w-0 items-center gap-2 text-sm">
            <span className="truncate text-on-surface-variant">{task.project?.name ?? 'Admin'}</span>
            <span className="material-symbols-outlined text-[16px] text-on-surface-variant" aria-hidden>chevron_right</span>
            <span className="shrink-0 font-medium">Task details</span>
          </p>
          {closeButton}
        </header>

        <div className="min-h-0 overflow-y-auto overscroll-contain">
        <fieldset disabled={isSaving} className="grid min-w-0 min-[720px]:grid-cols-[minmax(0,1fr)_19rem]">
          <div className="flex min-w-0 flex-col gap-4 p-4 sm:p-5">
            <div>
              <input
                ref={titleRef}
                aria-label="Title"
                placeholder="Untitled task"
                value={draft.title}
                onChange={(event) => setDraftField('title', event.target.value)}
                className="w-full rounded-md bg-transparent px-1 py-0.5 font-headline text-xl font-medium tracking-tight text-[var(--task-detail-primary)] placeholder:text-on-surface-variant focus-visible:outline-2 focus-visible:outline-accent sm:text-2xl"
              />
            </div>

            <textarea
              rows={3}
              aria-label="Description"
              placeholder="Notes and context"
              value={draft.description}
              onChange={(event) => setDraftField('description', event.target.value)}
              className="w-full resize-y rounded-lg border border-[var(--task-detail-divider)] bg-transparent p-2 text-sm leading-relaxed text-[var(--task-detail-primary)] placeholder:text-on-surface-variant focus-visible:outline-2 focus-visible:outline-accent"
            />

            <section>
              <div className="flex items-center justify-between border-b border-[var(--task-detail-divider)] pb-2.5">
                <h2 className="text-sm font-medium">Subtasks</h2>
                <span className="text-xs text-on-surface-variant tabular-nums">{task.subtasks.length}</span>
              </div>

              {task.subtasks.length > 0 ? (
                <div className="divide-y divide-[var(--task-detail-divider)]">
                  {task.subtasks.map((subtask) => (
                    <div key={subtask.id} className="group flex items-center gap-3 py-2">
                      <input
                        type="checkbox"
                        aria-label={`${subtask.checked ? 'Uncheck' : 'Check'} subtask ${subtask.title}`}
                        checked={subtask.checked}
                        disabled={task.status === 'completed'}
                        onChange={(event) => void onSetSubtaskChecked(subtask.id, event.target.checked)}
                        className="size-4 accent-[var(--task-detail-muted)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)]"
                      />
                      <SubtaskTitle id={subtask.id} title={subtask.title} disabled={task.status === 'completed'} onRename={(id, title) => onPatch(id, { title })} className={`min-w-0 flex-1 text-sm ${subtask.checked ? 'text-[var(--task-detail-muted)] line-through' : 'text-[var(--task-detail-primary)]'}`} />
                    </div>
                  ))}
                </div>
              ) : null}

              <form
                className="mt-3.5 flex gap-2"
                onSubmit={async (event) => {
                  event.preventDefault()
                  const title = subtaskTitle.trim()
                  if (!title || isAddingSubtask) return
                  setIsAddingSubtask(true)
                  try {
                    await onAddSubtask(task.id, title)
                    setSubtaskTitle('')
                  } finally {
                    setIsAddingSubtask(false)
                  }
                }}
              >
                <input
                  value={subtaskTitle}
                  onChange={(event) => setSubtaskTitle(event.target.value)}
                  placeholder="Add a subtask"
                  aria-label="New subtask title"
                  className="min-w-0 flex-1 rounded-[10px] border border-[var(--task-detail-input-border)] bg-transparent px-3 py-[9px] text-sm text-[var(--task-detail-primary)] outline-none transition-colors duration-120 placeholder:text-[var(--task-detail-muted)] hover:border-[var(--task-detail-input-hover)] focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)]"
                />
                <button
                  type="submit"
                  disabled={isAddingSubtask || !subtaskTitle.trim()}
                  className="rounded-[10px] border border-[var(--task-detail-input-border)] bg-transparent px-4 py-[9px] text-sm text-[var(--task-detail-secondary)] transition-colors duration-120 ease-out hover:border-[var(--task-detail-input-hover)] hover:text-[var(--task-detail-primary)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)] disabled:cursor-default disabled:opacity-40"
                >
                  Add
                </button>
              </form>
            </section>

            <details className="border-t border-[var(--task-detail-divider)]" onToggle={event => setShowHistory(event.currentTarget.open)}>
              <summary className="min-h-11 cursor-pointer content-center text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent">Change History</summary>
              {showHistory && task.id > 0 && <ChangeHistory scope="task" taskId={task.id} timezone={timezone} refreshKey={task.updated_at} />}
            </details>
          </div>

          <aside aria-label="Task properties" className="min-w-0 border-t border-[var(--task-detail-divider)] bg-[var(--task-detail-rail)] min-[720px]:border-t-0 min-[720px]:border-l">
            <div className="flex flex-col px-4 py-3 sm:px-5">
              {task.recurrence_kind !== 'quota_parent' ? (
                <button type="button" disabled={task.id < 0 || isDirty || isSaving} className="mb-2 inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg bg-done px-3 text-sm font-medium text-on-done hover:bg-done/90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:opacity-50 dark:bg-done-dark dark:text-on-done-dark" onClick={async () => {
                  if (await getActivityRepository().trackTask(task)) requestClose()
                  else setTrackingError(getActivityRepository().state.error ?? 'Could not start tracking')
                }}>
                  <span className="material-symbols-outlined text-[18px]" aria-hidden>play_arrow</span>
                  Track Task
                </button>
              ) : null}
              {trackingError ? <p role="alert" className="text-sm text-error dark:text-red-300">{trackingError}</p> : null}
              <PropertySelect label="Status" value={draft.status} onChange={(value) => setDraftField('status', value as TaskStatus)}>
                {TASK_STATUSES.map((status) => <option key={status} value={status}>{STATUS_LABELS[status]}</option>)}
              </PropertySelect>

              <PropertySelect label="Location" value={draft.locationId} onChange={(value) => setDraftField('locationId', value)}>
                <option value="">Admin</option>
                {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
              </PropertySelect>

              <PropertyRow label="Urgency" compact>
                <PriorityControl label="Urgency" value={draft.urgency} onChange={(value) => setDraftField('urgency', value)} />
              </PropertyRow>

              <PropertyRow label="Importance" compact>
                <PriorityControl label="Importance" value={draft.importance} onChange={(value) => setDraftField('importance', value)} />
              </PropertyRow>

              <div className="border-t border-[var(--task-detail-divider)] py-3">
                <TaskTypePathCombobox
                  key={task.id}
                  recommendationName={draft.title}
                  recommendationEnabled={!isSaving}
                  label="Task type"
                  allowUnset
                  taskTypes={taskTypes}
                  valueTaskTypeId={draft.taskTypeId ? Number(draft.taskTypeId) : null}
                  onSelectTaskTypeId={(id) => setDraftField('taskTypeId', id == null ? '' : String(id))}
                  onCreateTaskTypePath={onCreateTaskTypePath}
                />
              </div>

              <div>
                <TaskScheduleEditor label="Deadline" value={draft.deadline} today={today} timezone={timezone} onChange={(value) => setDraftField('deadline', value)} />
                <TaskScheduleEditor label="Reminder" value={draft.reminder} today={today} timezone={timezone} onChange={(value) => setDraftField('reminder', value)} error={reminderError || reminderSaveError} />
              </div>

              {plannedDates.length > 0 ? (
                <section aria-label="Planned Dates" className="border-t border-[var(--task-detail-divider)] py-3">
                  <h2 className="font-label text-[11px] uppercase tracking-[0.16em] text-[var(--task-detail-muted)]">Planned Dates</h2>
                  <div className="mt-2 flex flex-col gap-1">
                    {visiblePlannedDates.map((date) => {
                      const relative = plannedDateSummary([date], serverNowIso, timezone)?.relativeLabel
                      return (
                        <Link key={date} to={`/day/${date}`} className="rounded-lg px-2 py-1.5 text-sm text-[var(--task-detail-secondary)] transition-colors hover:bg-[var(--task-detail-field-hover)] hover:text-[var(--task-detail-primary)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)]">
                          {relative ? `${relative} · ` : ''}{formatPlannedDate(date, today)}
                        </Link>
                      )
                    })}
                  </div>
                  {plannedDates.length > 5 ? (
                    <button type="button" onClick={() => setShowAllPlannedDates((value) => !value)} className="mt-1 px-2 py-1 text-xs font-medium text-[var(--task-detail-secondary)] hover:text-[var(--task-detail-primary)]">
                      {showAllPlannedDates ? 'Show less' : `Show all (${plannedDates.length})`}
                    </button>
                  ) : null}
                </section>
              ) : null}

              <div className="border-t border-[var(--task-detail-divider)] py-4">
                <button
                  type="button"
                  aria-pressed={task.ready_to_plan}
                  aria-busy={readinessPending || undefined}
                  onClick={() => void onPatch(task.id, { ready_to_plan: !task.ready_to_plan })}
                  className={`flex w-full items-center justify-center gap-2 rounded-[10px] px-4 py-2.5 text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)] disabled:opacity-50 ${task.ready_to_plan ? 'bg-accent-tint text-accent dark:bg-accent-dark-tint dark:text-accent-dark' : 'border border-[var(--task-detail-input-border)] text-on-surface-variant hover:border-[var(--task-detail-input-hover)] hover:text-on-surface'}`}
                >
                  <span className="material-symbols-outlined text-[18px]" aria-hidden>{task.ready_to_plan ? 'event_available' : 'event_upcoming'}</span>
                  {task.ready_to_plan ? 'Ready to Plan' : 'Add to Ready to Plan'}
                </button>
                {readinessPending ? <p role="status" aria-label={`${task.title} readiness`} className="mt-2 text-xs text-[var(--task-detail-muted)]">Saving Ready to Plan…</p> : null}
                <ReadinessFailureNotice task={task} className="mt-2" />
                <ContextualHelp title="Ready to Plan">Planning readiness is separate from work status.</ContextualHelp>
              </div>
            </div>
          </aside>
        </fieldset>
        </div>
        <footer className="flex shrink-0 flex-wrap items-center justify-between gap-x-3 gap-y-1 border-t border-[var(--task-detail-divider)] bg-[var(--task-detail-dialog)] px-4 py-2 sm:px-5">
          {saveError || error ? <p role="alert" className="basis-full text-sm text-error dark:text-red-300">{saveError ? `${saveError} Your draft is kept. Try Save again.` : error}</p> : null}
          <button type="button" disabled={isSaving} onClick={() => void confirmTrash(task)} className="inline-flex min-h-10 items-center gap-1.5 rounded-lg px-2 text-sm text-error hover:bg-error/10 focus-visible:outline-2 focus-visible:outline-error disabled:opacity-50 dark:text-red-300">
            <span className="material-symbols-outlined text-[18px]" aria-hidden>delete</span>
            Move to Trash
          </button>
          <div className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
            {isDirty && !isSaving ? <p role="status" className="text-xs text-on-surface-variant">Unsaved changes</p> : null}
            <button type="button" disabled={!canSave} onClick={() => void save()} className="min-h-10 rounded-lg bg-accent px-4 text-sm font-medium text-on-accent hover:bg-accent/90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:cursor-default disabled:opacity-40 dark:bg-accent-dark dark:text-on-accent-dark">
              {isSaving ? 'Saving…' : 'Save'}
            </button>
          </div>
        </footer>
      </section>
    </div>
  )
}

function PropertyRow({ label, compact = false, children }: { label: string; compact?: boolean; children: React.ReactNode }) {
  return (
    <div className={`flex items-center justify-between gap-4 border-b border-[var(--task-detail-divider)] ${compact ? 'py-2.5' : 'py-3'}`}>
      <span className="shrink-0 text-[13px] text-[var(--task-detail-muted)]">{label}</span>
      {children}
    </div>
  )
}

function PropertySelect({ label, value, onChange, children }: { label: string; value: string; onChange: (value: string) => void; children: React.ReactNode }) {
  return (
    <PropertyRow label={label}>
      <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)} className="task-detail-select min-w-0 max-w-[12rem] cursor-pointer appearance-none border-0 bg-transparent py-1 pr-[22px] pl-2 text-right text-sm text-[var(--task-detail-primary)] outline-none transition-colors duration-120 ease-out hover:bg-[var(--task-detail-field-hover)] focus-visible:ring-1 focus-visible:ring-[var(--task-detail-muted)]">
        {children}
      </select>
    </PropertyRow>
  )
}

export function PriorityControl({ label, value, onChange }: { label: string; value: PriorityLevel | null; onChange: (value: PriorityLevel | null) => void }) {
  const groupRef = useRef<HTMLDivElement>(null)

  const moveSelection = (event: React.KeyboardEvent<HTMLButtonElement>, level: PriorityLevel) => {
    const key = event.key
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(key)) return
    event.preventDefault()
    const currentIndex = PRIORITY_LEVELS.indexOf(level)
    let nextIndex = currentIndex
    if (key === 'Home') nextIndex = 0
    else if (key === 'End') nextIndex = PRIORITY_LEVELS.length - 1
    else if (key === 'ArrowLeft' || key === 'ArrowUp') nextIndex = (currentIndex - 1 + PRIORITY_LEVELS.length) % PRIORITY_LEVELS.length
    else nextIndex = (currentIndex + 1) % PRIORITY_LEVELS.length
    const next = PRIORITY_LEVELS[nextIndex]
    onChange(next)
    groupRef.current?.querySelector<HTMLButtonElement>(`[data-priority="${next}"]`)?.focus()
  }

  return (
    <div ref={groupRef} role="radiogroup" aria-label={label} className="flex gap-0.5 rounded-full bg-[var(--task-detail-track)] p-0.5">
      {PRIORITY_LEVELS.map((level) => {
        const selected = value === level
        const shortLabel = level === 'medium' ? 'Med' : `${level[0].toUpperCase()}${level.slice(1)}`
        const fullLabel = level[0].toUpperCase() + level.slice(1)
        return (
          <button key={level} type="button" role="radio" aria-checked={selected} aria-label={fullLabel} title={fullLabel} data-priority={level} tabIndex={selected || (!value && level === 'low') ? 0 : -1} onClick={() => onChange(selected ? null : level)} onKeyDown={(event) => moveSelection(event, level)} className={`rounded-full px-[9px] py-[3px] text-xs transition-[color,background-color,transform] duration-150 ease-out focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)] ${selected ? 'bg-[var(--task-detail-selected)] text-[var(--task-detail-primary)]' : 'bg-transparent text-[var(--task-detail-muted)] hover:text-[var(--task-detail-secondary)]'}`}>
            {shortLabel}
          </button>
        )
      })}
    </div>
  )
}
