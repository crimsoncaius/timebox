import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { TaskTypePathCombobox } from '../../components/TaskTypePathCombobox'
import { api, type TaskType, type TimeGoal, type TimeGoalSettings, type TimeGoalUnit } from '../../lib/api'
import { formatBlockDuration } from '../../lib/duration'
import { defaultGoalStart, firstGoalPeriodEnd, formatGoalDate, formatGoalRange } from './goalDates'

const fieldClass = 'mt-1 w-full rounded-xl bg-surface-container-low px-3 py-2.5 text-on-surface focus-visible:outline-2 focus-visible:outline-planned'
const buttonClass = 'min-h-11 rounded-lg px-4 py-2 text-sm font-medium disabled:opacity-50'
const primaryClass = buttonClass + ' bg-planned text-white dark:text-[#0a1f3d]'
const targetPresets = [30, 60, 120, 240]

function GoalDialog({ title, busy, onClose, children }: {
  title: string
  busy: boolean
  onClose: () => void
  children: ReactNode
}) {
  const titleId = useId()
  const dialog = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
    return () => { if (element?.open) element.close() }
  }, [])

  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      className="m-auto max-h-[90dvh] w-[calc(100%_-_2rem)] max-w-lg overflow-auto rounded-2xl border border-outline-variant/20 bg-surface-container-lowest p-0 text-on-surface shadow-xl backdrop:bg-black/40"
      onCancel={event => {
        event.preventDefault()
        if (!busy) onClose()
      }}
    >
      <div className="space-y-5 p-5 sm:p-6">
        <h2 id={titleId} className="font-headline text-2xl font-light">{title}</h2>
        {children}
      </div>
    </dialog>
  )
}

export function TimeGoalEditor({ goal, today, timezone, onClose, onSaved }: {
  goal?: TimeGoal
  today: string
  timezone: string
  onClose: () => void
  onSaved: (goToCurrentWeek: boolean) => void
}) {
  const initialTarget = goal?.next_target_minutes ?? goal?.target_minutes ?? 240
  const [typeId, setTypeId] = useState<number | null>(goal?.task_type_id ?? null)
  const [unit, setUnit] = useState<TimeGoalUnit>(goal?.unit ?? 'week')
  const [interval, setInterval] = useState(String(goal?.interval ?? 1))
  const [hours, setHours] = useState(String(Math.floor(initialTarget / 60)))
  const [minutes, setMinutes] = useState(String(initialTarget % 60))
  const [customStart, setCustomStart] = useState<string | null>(null)
  const [types, setTypes] = useState<TaskType[] | null>(null)
  const [typeLoad, setTypeLoad] = useState({ attempt: 0, failed: false })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirmDiscard, setConfirmDiscard] = useState(false)

  useEffect(() => {
    let cancelled = false
    void api.listTaskTypes().then(rows => {
      if (!cancelled) setTypes(rows)
    }).catch(() => {
      if (!cancelled) setTypeLoad(load => ({ ...load, failed: true }))
    })
    return () => { cancelled = true }
  }, [typeLoad.attempt])

  const target = Number(hours) * 60 + Number(minutes)
  const repeat = Number(interval)
  const validInterval = Number.isInteger(repeat) && repeat >= 1 && repeat <= 100
  const validDuration = /^\d+$/.test(hours) && /^\d+$/.test(minutes) && Number(minutes) <= 59 && target >= 1 && target <= 525600
  const replacing = !!goal && (typeId !== goal.task_type_id || unit !== goal.unit || repeat !== goal.interval)
  const futureReplacement = replacing && goal.start_date > today
  const start = goal ? (replacing ? today : goal.start_date) : (customStart ?? defaultGoalStart(today, unit))
  const firstEnd = validInterval && /^\d{4}-\d{2}-\d{2}$/.test(start) && start >= '0001-01-01'
    ? firstGoalPeriodEnd(start, unit, repeat)
    : null
  const canSave = !!types && typeId !== null && validDuration && !!firstEnd && !futureReplacement
    && (!goal || replacing || target !== initialTarget)

  const cancel = () => {
    if (confirmDiscard) setConfirmDiscard(false)
    else if (typeId !== (goal?.task_type_id ?? null) || unit !== (goal?.unit ?? 'week') ||
      repeat !== (goal?.interval ?? 1) || !validDuration || target !== initialTarget || customStart !== null) {
      setConfirmDiscard(true)
    } else onClose()
  }

  const createType = async (name: string) => {
    setBusy(true)
    try {
      const created = await api.createTaskType({ name })
      setTypes(current => [...(current ?? []).filter(row => row.id !== created.id), created])
      return created
    } finally {
      setBusy(false)
    }
  }

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (busy || !canSave || typeId === null) return
    setBusy(true)
    setError(null)
    const settings: TimeGoalSettings = { task_type_id: typeId, unit, interval: repeat, target_minutes: target }
    try {
      if (!goal) await api.createTimeGoal({ ...settings, start_date: start })
      else if (replacing) await api.replaceTimeGoal(goal.id, settings)
      else await api.changeTimeGoalTarget(goal.id, target)
      onSaved(!goal || replacing)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not save this goal.')
      setBusy(false)
    }
  }

  return (
    <GoalDialog title={confirmDiscard ? 'Discard changes?' : goal ? 'Edit Time Goal' : 'New Time Goal'} busy={busy} onClose={cancel}>
      {confirmDiscard && (
        <>
          <p className="text-sm text-on-surface-variant">Your unsaved goal changes will be lost.</p>
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" autoFocus className={buttonClass + ' bg-surface-container-low'} onClick={() => setConfirmDiscard(false)}>Keep editing</button>
            <button type="button" className={buttonClass + ' text-error'} onClick={onClose}>Discard</button>
          </div>
        </>
      )}
      <form hidden={confirmDiscard} className="space-y-5" onSubmit={event => void save(event)} onKeyDown={event => {
        if (event.key === 'Enter' && event.target instanceof HTMLInputElement && event.target.role === 'combobox') {
          event.preventDefault()
        }
      }}>
        <fieldset disabled={busy} className="space-y-4 text-sm">
          {types ? <TaskTypePathCombobox
            label="Task Type"
            taskTypes={types}
            valueTaskTypeId={typeId}
            onSelectTaskTypeId={setTypeId}
            onCreateTaskTypePath={createType}
            recommendationEnabled={false}
          /> : typeLoad.failed ? (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-2 text-error">
              Could not load Task Types.
              <button type="button" className={buttonClass + ' bg-surface-container-low'} onClick={() => setTypeLoad(load => ({
                attempt: load.attempt + 1, failed: false,
              }))}>Retry Task Types</button>
            </div>
          ) : <p role="status">Loading Task Types…</p>}
          <p className="text-xs text-on-surface-variant">Actual Blocks in this type and its descendants count, including previously recorded time.</p>
          <div className="grid grid-cols-2 gap-3">
            <label>Target hours<input className={fieldClass} type="number" min={0} max={8760} required value={hours} onChange={e => setHours(e.target.value)} /></label>
            <label>Target minutes<input className={fieldClass} type="number" min={0} max={59} required value={minutes} onChange={e => setMinutes(e.target.value)} /></label>
          </div>
          {!goal && <div role="group" aria-label="Target presets" className="flex flex-wrap gap-2">
            {targetPresets.map(preset => (
              <button key={preset} type="button" aria-pressed={validDuration && target === preset}
                className="min-h-11 rounded-full bg-surface-container-low px-3 aria-pressed:bg-planned-surface aria-pressed:text-planned"
                onClick={() => {
                  setHours(String(Math.floor(preset / 60)))
                  setMinutes(String(preset % 60))
                }}>
                {formatBlockDuration(preset)}
              </button>
            ))}
          </div>}
          {!validDuration && <p className="text-error">Enter a target between 1 minute and 8,760 hours.</p>}
          <div className="grid grid-cols-2 gap-3">
            <label>Repeat every<input className={fieldClass} type="number" min={1} max={100} required value={interval} onChange={e => setInterval(e.target.value)} /></label>
            <label>Period unit
              <select className={fieldClass} value={unit} onChange={e => setUnit(e.target.value as TimeGoalUnit)}>
                <option value="day">Days</option><option value="week">Weeks</option><option value="month">Months</option>
              </select>
            </label>
          </div>
          {!goal && <label className="block">Start date<input className={fieldClass} type="date" min="0001-01-01" max="9998-12-31" required value={start} onChange={e => setCustomStart(e.target.value)} /></label>}
          {!validInterval && <p className="text-error">Enter a repeat interval from 1 to 100.</p>}
          {validInterval && !firstEnd && <p className="text-error">Choose a start date and interval with a valid period end.</p>}
        </fieldset>
        <div className="space-y-1 rounded-xl bg-surface-container-low p-4 text-sm text-on-surface-variant">
          {futureReplacement ? <p>A goal can be replaced once it starts. To use different settings sooner, delete it and create a new goal.</p>
            : replacing ? (
              <>
                <p className="font-medium text-on-surface">Replace from {formatGoalDate(today)}</p>
                <p>The existing goal ends today. An unmet final period is excused, and its history is kept.</p>
                {firstEnd && validDuration && <p>The replacement starts with a full {formatBlockDuration(target)} target for {formatGoalRange(start, firstEnd)}.</p>}
              </>
            ) : goal ? (
              <>
                <p className="font-medium text-on-surface">Takes effect {formatGoalDate(goal.next_target_date)}</p>
                <p>The current period keeps its {formatBlockDuration(goal.target_minutes)} target. Earlier periods keep their targets.</p>
              </>
            ) : firstEnd && validDuration ? (
              <>
                <p className="font-medium text-on-surface">{formatBlockDuration(target)} by {formatGoalDate(firstEnd)}</p>
                <p>First period · {formatGoalRange(start, firstEnd)}</p>
                {start !== defaultGoalStart(start, unit) && <p>This first period is shorter. The full target applies.</p>}
              </>
            ) : null}
          <p className="text-xs">Reporting time zone · {timezone}</p>
        </div>
        {error && <p role="alert" className="text-sm text-error">{error}</p>}
        <div className="flex flex-wrap justify-end gap-2">
          <button type="button" className={buttonClass + ' bg-surface-container-low'} disabled={busy} onClick={cancel}>Cancel</button>
          <button type="submit" className={primaryClass} disabled={busy || !canSave}>
            {busy ? 'Saving…' : !goal ? 'Create Time Goal' : replacing ? 'Replace goal' : 'Save target'}
          </button>
        </div>
      </form>
    </GoalDialog>
  )
}

export function TimeGoalDeleteDialog({ goal, onClose, onDeleted }: {
  goal: TimeGoal
  onClose: () => void
  onDeleted: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const remove = async () => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      await api.deleteTimeGoal(goal.id)
      onDeleted()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not delete this goal.')
      setBusy(false)
    }
  }

  return (
    <GoalDialog title="Delete this goal?" busy={busy} onClose={onClose}>
      <p className="text-sm text-on-surface-variant">Permanently remove the {goal.task_type} goal and all its targets and results. Recorded time stays in your Actual Blocks.</p>
      {error && <p role="alert" className="text-sm text-error">{error}</p>}
      <div className="flex justify-end gap-2">
        <button type="button" autoFocus className={buttonClass + ' bg-surface-container-low'} disabled={busy} onClick={onClose}>Cancel</button>
        <button type="button" className={buttonClass + ' bg-error text-on-error'} disabled={busy} onClick={() => void remove()}>
          {busy ? 'Deleting…' : 'Delete goal'}
        </button>
      </div>
    </GoalDialog>
  )
}
