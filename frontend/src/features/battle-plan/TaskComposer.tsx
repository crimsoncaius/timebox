import { useEffect, useRef, useState } from 'react'
import {
  PRIORITY_LEVELS,
  STATUS_LABELS,
} from '../../lib/battlePlan'
import type {
  BattleTaskWrite,
  PriorityLevel,
  Project,
  TaskStatus,
  TaskType,
} from '../../lib/api'
import { TaskTypePathCombobox, type ShownTaskType } from '../../components/TaskTypePathCombobox'
import { DayCalendarPopover } from '../../components/DayCalendarPopover'
import { addDaysIso, calendarIsoDateInTimeZone, zonedLocalToIso } from '../../lib/time'

type Picker = 'due' | 'urgency' | 'impact'

const priorityIcons: Record<PriorityLevel, string> = {
  high: 'keyboard_double_arrow_up',
  medium: 'drag_handle',
  low: 'keyboard_arrow_down',
}

const chipBase = 'flex h-[30px] items-center rounded-full text-xs transition-[background,border-color] duration-[120ms]'

export function TaskComposer({
  status,
  primary = false,
  dismissRequest,
  projects,
  taskTypes,
  fixedProjectId,
  timezone,
  serverNowIso,
  onCreate,
  onCreateTaskTypePath,
}: {
  status: TaskStatus
  primary?: boolean
  dismissRequest?: () => void
  projects: Project[]
  taskTypes: TaskType[]
  fixedProjectId: number | null | undefined
  timezone: string
  serverNowIso: string
  onCreate: (task: BattleTaskWrite) => Promise<void>
  onCreateTaskTypePath: (path: string) => Promise<TaskType>
}) {
  const [expanded, setExpanded] = useState(false)
  const open = expanded || !!dismissRequest
  const [busy, setBusy] = useState(false)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [projectId, setProjectId] = useState(() => fixedProjectId == null ? '' : String(fixedProjectId))
  const [pendingPath, setPendingPath] = useState<string>()
  const [taskTypeId, setTaskTypeId] = useState<string>()
  const [shownType, setShownType] = useState<ShownTaskType>()
  const [urgency, setUrgency] = useState<PriorityLevel | ''>('')
  const [importance, setImportance] = useState<PriorityLevel | ''>('')
  const [deadlineDate, setDeadlineDate] = useState('')
  const [deadlineAt, setDeadlineAt] = useState('')
  const [openPicker, setOpenPicker] = useState<Picker | null>(null)
  const formRef = useRef<HTMLFormElement>(null)

  const today = calendarIsoDateInTimeZone(serverNowIso, timezone)
  const tomorrow = addDaysIso(today, 1)
  const nextWeek = addDaysIso(today, 7)
  const effectiveProjectId = fixedProjectId === undefined ? projectId : fixedProjectId == null ? '' : String(fixedProjectId)
  const projectName = effectiveProjectId
    ? projects.find((project) => project.id === Number(effectiveProjectId))?.name ?? 'Project'
    : 'Admin'

  useEffect(() => {
    if (!openPicker) return
    const dismiss = (event: PointerEvent) => {
      const picker = (event.target as Element | null)?.closest?.('[data-picker]')
      if (picker?.getAttribute('data-picker') !== openPicker) setOpenPicker(null)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [openPicker])

  const reset = () => {
    dismissRequest?.()
    setExpanded(false)
    setTitle('')
    setDescription('')
    setProjectId(fixedProjectId == null ? '' : String(fixedProjectId))
    setTaskTypeId(undefined)
    setPendingPath(undefined)
    setUrgency('')
    setImportance('')
    setDeadlineDate('')
    setDeadlineAt('')
    setOpenPicker(null)
  }

  const close = () => {
    if (busy) return
    reset()
  }

  const updateTitle = (value: string) => {
    let next = value

    next = next.replace(/(^|\s)!((?:high|medium|low))(?=\s|$)/gi, (_match, prefix: string, level: string) => {
      setUrgency(level.toLowerCase() as PriorityLevel)
      return prefix
    })
    next = next.replace(/(^|\s)~((?:high|medium|low))(?=\s|$)/gi, (_match, prefix: string, level: string) => {
      setImportance(level.toLowerCase() as PriorityLevel)
      return prefix
    })

    if (fixedProjectId === undefined) {
      next = next.replace(/(^|\s)#([^\s]+)(?=\s|$)/g, (match, prefix: string, token: string) => {
        const normalized = normalizeShortcut(token)
        const project = projects.find((item) => normalizeShortcut(item.name) === normalized)
        if (!project) return match
        setProjectId(String(project.id))
        return prefix
      })
    }

    setTitle(next.replace(/ {2,}/g, ' '))
  }

  const setDueDate = (value: string) => {
    setDeadlineDate(value)
    setDeadlineAt('')
    setOpenPicker(null)
  }

  return (
    <>
      <button
        type="button"
        aria-label={primary ? 'New task' : `Add ${STATUS_LABELS[status]} task`}
        aria-expanded={open}
        title={primary ? undefined : `Add ${STATUS_LABELS[status]} task`}
        className={`inline-flex shrink-0 items-center justify-center gap-1 rounded-lg focus-visible:outline-2 focus-visible:outline-accent ${primary ? 'min-h-10 bg-accent px-2.5 text-sm font-medium text-on-accent hover:bg-accent/90 dark:bg-accent-dark dark:text-on-accent-dark' : 'ml-auto size-8 text-on-surface-variant hover:bg-surface-container'}`}
        onClick={() => open ? close() : setExpanded(true)}
      >
        <span className="material-symbols-outlined text-[18px]" aria-hidden>add</span>
        {primary ? 'New task' : null}
      </button>
    {open ? (
    <form
      ref={formRef}
      aria-label="New task"
      className={`relative mb-2 min-w-0 basis-full rounded-xl border border-outline-variant/60 bg-surface-container-lowest p-3 ${primary ? 'ml-auto max-w-sm' : ''}`}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return
        event.preventDefault()
        event.stopPropagation()
        if (openPicker) setOpenPicker(null)
        else close()
      }}
      onSubmit={async (event) => {
        event.preventDefault()
        const cleanTitle = title.trim()
        if (!cleanTitle || busy) return
        setBusy(true)
        try {
          await onCreate({
            title: cleanTitle,
            description,
            status: status === 'blocked' ? 'open' : status,
            is_blocked: status === 'blocked',
            project_id: fixedProjectId === undefined
              ? (projectId ? Number(projectId) : null)
              : fixedProjectId,
            ...(pendingPath ? { task_type_path: pendingPath } : taskTypeId === undefined ? shownType : { task_type_id: taskTypeId ? Number(taskTypeId) : null }),
            urgency: urgency || null,
            importance: importance || null,
            deadline_date: deadlineDate || null,
            deadline_at: deadlineAt ? zonedLocalToIso(deadlineAt, timezone) : null,
            reminder_at: null,
          })
          reset()
        } catch {
          // The page owns the API error message; keep this draft intact for retry.
        } finally {
          setBusy(false)
        }
      }}
    >
      <input
        autoFocus
        aria-label="Task title"
        placeholder="Task name  ·  #project  !urgency  ~impact"
        value={title}
        onChange={(event) => updateTitle(event.target.value)}
        className="w-full bg-transparent p-0 font-headline text-[17px] font-normal tracking-[-0.015em] text-on-surface outline-none placeholder:text-on-surface-variant/60"
      />
      <textarea
        aria-label="Task description"
        placeholder="Description"
        rows={1}
        value={description}
        onChange={(event) => setDescription(event.target.value)}
        className="mt-2 w-full resize-none bg-transparent p-0 text-[13px] leading-[1.6] outline-none placeholder:text-on-surface-variant/60"
      />

      <div className="mt-3.5 flex flex-wrap items-center gap-x-1.5 gap-y-[7px]">
        <div className={`${chipBase} max-w-full gap-1.5 border border-outline-variant/55 bg-surface-container px-[11px] text-on-surface`} title={`Location: ${projectName}`}>
          <span className="material-symbols-outlined text-[15px]" aria-hidden>folder_open</span>
          <span className="truncate">{projectName}</span>
        </div>

        <AttributeChip
          label="Due"
          icon="calendar_today"
          value={dueLabel(deadlineDate, today, tomorrow, nextWeek)}
          open={openPicker === 'due'}
          onToggle={() => setOpenPicker((current) => current === 'due' ? null : 'due')}
          onClear={() => { setDeadlineDate(''); setDeadlineAt('') }}
        >
          <ChipMenu label="Due" options={[
            { label: 'Today', icon: 'today', active: deadlineDate === today, onSelect: () => setDueDate(today) },
            { label: 'Tomorrow', icon: 'event', active: deadlineDate === tomorrow, onSelect: () => setDueDate(tomorrow) },
            { label: 'Next week', icon: 'date_range', active: deadlineDate === nextWeek, onSelect: () => setDueDate(nextWeek) },
          ]} extra={<DayCalendarPopover
            value={deadlineDate}
            todayIso={today}
            onSelect={setDueDate}
            triggerLabel="Pick a date"
            triggerClassName="flex w-full items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-left text-[13px] text-on-surface hover:bg-surface-container-low"
            portal
          />} />
        </AttributeChip>

        <AttributeChip
          label="Urgency"
          icon="bolt"
          value={capitalize(urgency)}
          open={openPicker === 'urgency'}
          onToggle={() => setOpenPicker((current) => current === 'urgency' ? null : 'urgency')}
          onClear={() => setUrgency('')}
        >
          <PriorityMenu label="Urgency" value={urgency} onSelect={(value) => { setUrgency(value); setOpenPicker(null) }} />
        </AttributeChip>

        <AttributeChip
          label="Impact"
          icon="flag"
          value={capitalize(importance)}
          open={openPicker === 'impact'}
          onToggle={() => setOpenPicker((current) => current === 'impact' ? null : 'impact')}
          onClear={() => setImportance('')}
        >
          <PriorityMenu label="Impact" value={importance} onSelect={(value) => { setImportance(value); setOpenPicker(null) }} />
        </AttributeChip>
      </div>
      <div className="mt-3">
        <TaskTypePathCombobox
          pendingPath={pendingPath} onPendingPath={setPendingPath} onPreview={setShownType} automatic={taskTypeId === undefined} recommendationName={title} recommendationEnabled={!busy}
          label="Task type"
          allowUnset
          taskTypes={taskTypes}
          valueTaskTypeId={taskTypeId ? Number(taskTypeId) : null}
          onSelectTaskTypeId={(id) => setTaskTypeId(id == null ? '' : String(id))}
          onCreateTaskTypePath={onCreateTaskTypePath}
        />
      </div>

      <div className="mt-3 flex items-center justify-end gap-1.5">
        <button
          type="button"
          aria-label="Cancel"
          disabled={busy}
          onClick={close}
          className="flex size-8 items-center justify-center rounded-full text-on-surface-variant transition hover:bg-surface-container-low disabled:opacity-40"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
            <path d="M6 6l12 12M6 18 18 6" />
          </svg>
        </button>
        <button
          type="submit"
          aria-label="Add task"
          disabled={busy || !title.trim()}
          className="flex size-[34px] items-center justify-center rounded-full bg-on-surface text-on-primary transition disabled:cursor-not-allowed disabled:bg-surface-container-high disabled:text-inverse-on-surface"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
            <path d="M12 20V4m-7 7 7-7 7 7" />
          </svg>
        </button>
      </div>
    </form>
    ) : null}
    </>
  )
}

function AttributeChip({
  label,
  icon,
  value,
  open,
  onToggle,
  onClear,
  children,
}: {
  label: string
  icon: string
  value: string
  open: boolean
  onToggle: () => void
  onClear: () => void
  children: React.ReactNode
}) {
  const isSet = Boolean(value)
  return (
    <div data-picker={label.toLowerCase()}>
      <div className={[
        chipBase,
        open
          ? 'border border-primary bg-primary-fixed text-on-surface'
          : isSet
            ? 'border border-outline-variant/55 bg-surface-container text-on-surface'
            : 'border border-dashed border-outline-variant/85 bg-transparent text-outline',
      ].join(' ')}>
        <button
          type="button"
          aria-label={label}
          aria-expanded={open}
          onClick={onToggle}
          className={`flex h-full min-w-0 items-center gap-1.5 ${isSet ? 'pl-[11px]' : 'px-[11px]'}`}
        >
          <span className="material-symbols-outlined text-[15px]" aria-hidden>{icon}</span>
          <span className="max-w-32 truncate">{value || label}</span>
        </button>
        {isSet ? (
          <button
            type="button"
            aria-label="Clear"
            onClick={onClear}
            className="h-[30px] py-0 pl-0.5 pr-[9px] text-[13px] text-outline transition-colors hover:text-on-surface"
          >
            ×
          </button>
        ) : null}
      </div>
      {open ? children : null}
    </div>
  )
}

function PriorityMenu({ label, value, onSelect }: { label: string; value: PriorityLevel | ''; onSelect: (value: PriorityLevel) => void }) {
  return (
    <ChipMenu label={label} options={[...PRIORITY_LEVELS].reverse().map((level) => ({
      label: capitalize(level),
      icon: priorityIcons[level],
      active: value === level,
      onSelect: () => onSelect(level),
    }))} />
  )
}

function ChipMenu({ label, options, extra }: {
  label: string
  options: Array<{ label: string; icon: string; active: boolean; onSelect: () => void }>
  extra?: React.ReactNode
}) {
  return (
    <div role="menu" aria-label={label} className="absolute inset-x-3 z-40 mt-1 rounded-xl border border-outline-variant/60 bg-surface-container-lowest p-1.5 shadow-lg">
      {options.map((option) => (
        <button
          key={option.label}
          type="button"
          role="menuitemradio"
          aria-checked={option.active}
          onClick={option.onSelect}
          className="flex w-full items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-left text-[13px] text-on-surface transition hover:bg-surface-container-low"
        >
          <span className="material-symbols-outlined text-[17px] text-outline" aria-hidden>{option.icon}</span>
          <span className="min-w-0 flex-1 truncate">{option.label}</span>
          <span className={`text-xs text-primary ${option.active ? 'opacity-100' : 'opacity-0'}`} aria-hidden>✓</span>
        </button>
      ))}
      {extra}
    </div>
  )
}

function capitalize(value: string) {
  return value ? `${value[0].toUpperCase()}${value.slice(1)}` : ''
}

function normalizeShortcut(value: string) {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, '')
}

function dueLabel(value: string, today: string, tomorrow: string, nextWeek: string) {
  if (!value) return ''
  if (value === today) return 'Today'
  if (value === tomorrow) return 'Tomorrow'
  if (value === nextWeek) return 'Next week'
  return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' })
    .format(new Date(`${value}T12:00:00Z`))
}
