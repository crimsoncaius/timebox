import { ContextualHelp } from '../../components/ContextualHelp'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Layout } from '../../components/Layout'
import {
  api,
  type PriorityLevel,
  type Project,
  type ProjectWrite,
  type RecurrenceFrequency,
  type RecurrenceMode,
  type RecurrencePreview,
  type RecurrenceRuleWrite,
  type RecurrenceStatus,
  type RecurringTemplate,
  type RecurringPreplanningUnavailableSlot,
  type RecurringTemplateWrite,
  type TaskType,
} from '../../lib/api'
import { formatMinuteLabel24 } from '../../lib/time'
import { BattlePlanSidebar } from './BattlePlanSidebar'
import { persistBattlePlanScope, projectTaskCount, scheduledChecklistItems, type BattlePlanScope } from './battlePlanState'
import { ProjectEditor } from './ProjectEditor'
import { PriorityControl } from './TaskDetailPanel'
import { TaskTypePathCombobox } from '../../components/TaskTypePathCombobox'
import { errorMessage } from '../../lib/errors'
import { CalendarDateField } from '../../components/CalendarDateField'
import { useModalFocus } from '../../components/useModalFocus'
import { useReadinessCoordinator } from '../readiness/readinessCoordinator'
import { RecurringHabitTracking } from './RecurringHabitTracking'

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const buttonClass = 'min-h-11 rounded-xl px-3.5 py-2 text-sm font-medium transition focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary/30'
const seriesColumns = 'md:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,.85fr)]'

function displayDate(value: string | null) {
  if (!value) return '—'
  return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}T12:00:00Z`))
}

function nextOccurrenceLabel(date: string, today: string | null) {
  if (date === today) return 'Today'
  const days = today ? (Date.parse(date) - Date.parse(today)) / 86_400_000 : 0
  if (days === 1) return 'Tomorrow'
  return days > 1 ? `${displayDate(date)} · in ${days}d` : displayDate(date)
}

function displayWindow(start: string, end: string) {
  if (start === end) return displayDate(start)
  const startDate = new Date(`${start}T12:00:00Z`)
  const endDate = new Date(`${end}T12:00:00Z`)
  const formatter = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' })
  return `${formatter.format(startDate)}–${formatter.format(endDate)}`
}

export function RecurringPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const navigate = useNavigate()
  const [status, setStatus] = useState<RecurrenceStatus>(() => {
    const linkedStatus = searchParams.get('status')
    return linkedStatus === 'paused' || linkedStatus === 'ended' ? linkedStatus : 'active'
  })
  const initialStatus = useRef(status)
  const [templates, setTemplates] = useState<RecurringTemplate[]>([])
  const [projects, setProjects] = useState<Project[]>([])
  const [taskTypes, setTaskTypes] = useState<TaskType[]>([])
  const [loadedStatus, setLoadedStatus] = useState<RecurrenceStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<RecurringTemplate | null>(null)
  const [mobileSidebar, setMobileSidebar] = useState(false)
  const [projectEditor, setProjectEditor] = useState<Project | null | undefined>(undefined)
  const [projectEditorCount, setProjectEditorCount] = useState(0)
  const [applicationToday, setApplicationToday] = useState<string | null>(null)
  const [dateError, setDateError] = useState<string | null>(null)
  const [dateRetry, setDateRetry] = useState(0)
  const latestLoadRequest = useRef(0)
  const selectedId = Number(searchParams.get('recurring')) || null
  const selected = templates.find((template) => template.id === selectedId) ?? null
  const visibleTemplates = templates.filter((template) => template.status === status)
  const formApplicationToday = editing?.start_date ?? applicationToday

  const load = useCallback(async (nextStatus: RecurrenceStatus) => {
    const requestId = ++latestLoadRequest.current
    setLoading(true)
    setError(null)
    try {
      const [rows, projectRows, typeRows] = await Promise.all([
        api.listRecurringTemplates(nextStatus), api.listProjects(), api.listTaskTypes(),
      ])
      if (requestId !== latestLoadRequest.current) return
      setLoadedStatus(nextStatus)
      setTemplates(rows)
      setProjects(projectRows)
      setTaskTypes(typeRows)
    } catch (cause) {
      if (requestId !== latestLoadRequest.current) return
      setLoadedStatus(null)
      setError(errorMessage(cause, 'Could not load recurring tasks. Please retry.'))
    } finally {
      if (requestId === latestLoadRequest.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load(initialStatus.current)
    return () => { latestLoadRequest.current += 1 }
  }, [load])

  useEffect(() => {
    let active = true
    void api.health().then((health) => {
      if (!active) return
      setApplicationToday(health.today)
      setDateError(null)
    }).catch(() => { if (active) setDateError('Could not load Today. Retry to create a recurring task.') })
    return () => { active = false }
  }, [dateRetry])

  const lifecycle = async (template: RecurringTemplate, action: 'pause' | 'resume' | 'end') => {
    setError(null)
    try {
      if (action === 'pause') await api.pauseRecurringTemplate(template.id)
      if (action === 'resume') await api.resumeRecurringTemplate(template.id)
      if (action === 'end') {
        if (!window.confirm(`End “${template.title}”? Future pristine tasks will be removed.`)) return
        await api.endRecurringTemplate(template.id)
      }
      setSearchParams({ view: 'recurring' })
      await load(status)
    } catch (cause) {
      setError(errorMessage(cause, 'Recurring action failed'))
    }
  }

  const openBattlePlanScope = (scope: BattlePlanScope) => {
    persistBattlePlanScope(scope)
    navigate('/battle-plan')
  }

  const openProject = async (project: Project) => {
    setProjectEditor(project)
    try {
      const [active, archived, trash] = await Promise.all([
        api.listBattleTasks('active'), api.listBattleTasks('archived'), api.listBattleTasks('trash'),
      ])
      setProjectEditorCount(projectTaskCount([...active.items, ...archived.items, ...trash.items], project.id))
    } catch {
      setProjectEditorCount(0)
    }
  }

  return (
    <Layout mainClassName="w-full px-4 py-5 sm:px-6 lg:px-8">
      <div className="mb-6 flex items-center justify-between lg:hidden">
        <button type="button" aria-expanded={mobileSidebar} className="min-h-11 rounded-xl bg-surface-container-low px-3 py-2 text-sm dark:bg-dark-surface-container" onClick={() => setMobileSidebar(true)}>Lists & projects</button>
      </div>
      <div className="flex gap-6">
        <BattlePlanSidebar
          open={mobileSidebar}
          collection="active"
          scope="all"
          recurring
          projects={projects}
          onReorderProjects={async (ids) => { setProjects(await api.reorderProjects(ids)) }}
          onClose={() => setMobileSidebar(false)}
          onScope={openBattlePlanScope}
          onCollection={(collection) => navigate(`/battle-plan?collection=${collection}`)}
          onNewProject={() => { setProjectEditorCount(0); setProjectEditor(null) }}
          onEditProject={(project) => void openProject(project)}
        />

        <section className="min-w-0 max-w-6xl flex-1">
          <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
            <div className="flex items-center">
              <h1 className="font-headline text-2xl font-medium tracking-tight">Recurring</h1>
              <ContextualHelp title="Recurring tasks">Recurring Task Series create independent Tasks seven days ahead.</ContextualHelp>
            </div>
            <button type="button" disabled={!applicationToday} className="inline-flex min-h-11 items-center gap-1.5 rounded-lg bg-accent px-3 text-sm font-medium text-on-accent hover:bg-accent/90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:cursor-wait disabled:opacity-50 dark:bg-accent-dark dark:text-on-accent-dark dark:hover:bg-accent-dark/90" onClick={() => { if (applicationToday) setCreating(true) }}>
              <span className="material-symbols-outlined text-base" aria-hidden>add</span>
              New recurring task
            </button>
          </header>

          <div role="group" aria-label="Recurring task status" className="mt-4 flex w-fit flex-wrap gap-1 rounded-lg bg-surface-container-low p-1 dark:bg-dark-surface-container-low">
            {(['active', 'paused', 'ended'] as const).map((value) => (
              <button key={value} type="button" aria-pressed={status === value} onClick={() => { setStatus(value); setSearchParams({ view: 'recurring' }); void load(value) }} className="min-h-11 rounded-md px-3 text-sm font-medium text-on-surface-variant hover:bg-surface-container focus-visible:outline-2 focus-visible:outline-accent aria-pressed:bg-surface-container-lowest aria-pressed:text-on-surface dark:hover:bg-dark-surface-container dark:aria-pressed:bg-dark-surface-container-high">
                {value[0].toUpperCase() + value.slice(1)}
              </button>
            ))}
          </div>

          {dateError && <div role="alert" className="mt-4 text-sm text-error dark:text-error-container">{dateError} <button type="button" className="min-h-11 underline" onClick={() => setDateRetry(value => value + 1)}>Retry date</button></div>}
          {error && <div role="alert" className="mt-4 rounded-lg bg-error-container/15 px-4 py-3 text-sm text-on-error-container dark:text-error-container">{error}</div>}
          {loading && loadedStatus !== status && <p role="status" className="mt-5 text-sm text-on-surface-variant">Loading recurring tasks…</p>}
          {loadedStatus === status && !error && visibleTemplates.length === 0 && (
            <div className="mt-4 rounded-lg border border-dashed border-outline-variant/35 px-4 py-8 text-center dark:border-dark-outline-variant">
              <p className="font-headline text-base font-medium">No {status} recurring tasks</p>
              {status === 'active' && <p className="mt-1 text-sm text-on-surface-variant">Create a schedule or period quota to populate this view.</p>}
            </div>
          )}

          {visibleTemplates.length > 0 && (
            <div className="mt-4 rounded-lg border border-outline-variant/25 bg-surface-container-lowest dark:border-dark-outline-variant dark:bg-dark-surface-container-low">
              <div aria-hidden className="hidden grid-cols-[minmax(0,1fr)_2.75rem] gap-2 border-b border-outline-variant/25 px-3.5 py-2.5 text-xs font-medium text-on-surface-variant md:grid dark:border-dark-outline-variant">
                <div className={`grid gap-3 ${seriesColumns}`}><span>Series</span><span>Schedule</span><span>Next</span><span>Features</span></div>
              </div>
              <ul role="list" aria-label={`${status} recurring tasks`} className="divide-y divide-outline-variant/25 dark:divide-dark-outline-variant">
                {visibleTemplates.map((template) => (
                  <TemplateRow
                    key={template.id}
                    template={template}
                    today={applicationToday}
                    selected={template.id === selectedId}
                    onSelect={() => setSearchParams({ view: 'recurring', recurring: String(template.id) })}
                    onEdit={() => setEditing(template)}
                    onLifecycle={(action) => void lifecycle(template, action)}
                  />
                ))}
              </ul>
            </div>
          )}
        </section>
      </div>

      {selected && !editing ? <TemplateDetail template={selected} today={applicationToday} onChanged={() => load(status)} onHabitTrackingChanged={(saved) => setTemplates((rows) => rows.map((row) => row.id === saved.id ? saved : row))} onClose={() => setSearchParams({ view: 'recurring' })} onEdit={() => setEditing(selected)} /> : null}
      {(creating || editing) && formApplicationToday ? (
        <TemplateForm
          initialMode={editing?.mode ?? 'scheduled'}
          template={editing}
          applicationToday={formApplicationToday}
          taskTypes={taskTypes}
          onCreateTaskTypePath={async (name) => {
            const created = await api.createTaskType({ name })
            setTaskTypes(await api.listTaskTypes())
            return created
          }}
          onClose={() => { setCreating(false); setEditing(null) }}
          onSaved={async (saved) => {
            setCreating(false)
            setEditing(null)
            setStatus(saved.status)
            setSearchParams({ view: 'recurring', recurring: String(saved.id) })
            await load(saved.status)
          }}
        />
      ) : null}
      {projectEditor !== undefined ? (
        <ProjectEditor
          project={projectEditor}
          taskCount={projectEditorCount}
          onClose={() => setProjectEditor(undefined)}
          onSave={async (body: ProjectWrite) => {
            if (projectEditor) await api.patchProject(projectEditor.id, body)
            else await api.createProject(body)
            setProjects(await api.listProjects())
            setProjectEditor(undefined)
          }}
          onDelete={projectEditor ? async () => {
            await api.deleteProject(projectEditor.id)
            setProjects(await api.listProjects())
            setProjectEditor(undefined)
          } : null}
        />
      ) : null}
    </Layout>
  )
}

function TemplateRow({ template, today, selected, onSelect, onEdit, onLifecycle }: {
  template: RecurringTemplate
  today: string | null
  selected: boolean
  onSelect: () => void
  onEdit: () => void
  onLifecycle: (action: 'pause' | 'resume' | 'end') => void
}) {
  const actions = useRef<HTMLDetailsElement>(null)
  const trigger = useRef<HTMLElement>(null)
  const metadataId = `series-${template.id}`
  const conflicts = template.preplanning_schedule?.unavailable_slots?.length ?? 0
  const items = scheduledChecklistItems(template)
  const habit = template.track_as_habit ? 'Habit' : items.some((item) => item.track_as_habit) ? 'Checklist habits' : null
  const preplanning = template.preplanning_mode === 'ready_to_plan' ? 'Ready to Plan' : template.preplanning_schedule ? 'Pre-planned' : null
  const menuButton = 'block min-h-11 w-full rounded-md px-3 text-left text-sm hover:bg-surface-container-low focus-visible:outline-2 focus-visible:outline-accent dark:hover:bg-dark-surface-container-high'

  const closeActions = () => {
    trigger.current?.focus()
    if (actions.current) actions.current.open = false
  }

  return (
    <li className={`grid grid-cols-[minmax(0,1fr)_2.75rem] items-start gap-2 rounded-md px-3.5 py-1 md:items-center ${selected ? 'bg-accent-tint dark:bg-accent-dark-tint' : 'hover:bg-surface-container-low/70 dark:hover:bg-dark-surface-container/60'}`}>
      <button type="button" aria-label={template.title} aria-describedby={`${metadataId}-schedule ${metadataId}-next ${metadataId}-features`} onClick={onSelect} className={`grid min-h-11 min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 rounded-md py-2 text-left focus-visible:outline-2 focus-visible:outline-accent ${seriesColumns}`}>
        <span className="col-span-2 min-w-0 md:col-span-1">
          <span className="block wrap-anywhere text-sm font-medium">{template.title}</span>
          {(template.task_type || items.length > 0) && <span className="mt-0.5 block wrap-anywhere text-xs text-on-surface-variant">
            {[template.task_type?.name, items.length ? `${items.length} ${items.length === 1 ? 'item' : 'items'}` : null].filter(Boolean).join(' · ')}
          </span>}
          {conflicts > 0 && <span className="mt-0.5 block text-xs text-[#8a5300] dark:text-[#f0b86b]">{conflicts} planned {conflicts === 1 ? 'slot needs' : 'slots need'} attention</span>}
        </span>
        <span id={`${metadataId}-schedule`} className="text-xs text-on-surface-variant md:text-sm">{template.cadence}</span>
        <span id={`${metadataId}-next`} className="text-right text-xs text-on-surface-variant tabular-nums md:text-left md:text-sm">
          <span className="md:sr-only">Next: </span>
          {template.next_occurrence
            ? <time dateTime={template.next_occurrence}>{nextOccurrenceLabel(template.next_occurrence, today)}</time>
            : <><span aria-hidden>—</span><span className="sr-only">None scheduled</span></>}
        </span>
        <span id={`${metadataId}-features`} className="col-span-2 flex flex-wrap gap-1.5 empty:hidden md:col-span-1">
          {[habit, preplanning].filter((feature) => feature !== null).map((feature) => (
            <span key={feature} className="rounded-md bg-surface-container px-1.5 py-0.5 text-xs text-on-surface-variant dark:bg-dark-surface-container">{feature}</span>
          ))}
        </span>
      </button>
      <details
        ref={actions}
        className="relative"
        onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false }}
        onKeyDown={(event) => {
          if (event.key !== 'Escape' || !event.currentTarget.open) return
          event.preventDefault()
          closeActions()
        }}
      >
        <summary ref={trigger} aria-label={`Actions for ${template.title}`} className="grid size-11 cursor-pointer list-none place-items-center rounded-md text-on-surface-variant hover:bg-surface-container focus-visible:outline-2 focus-visible:outline-accent dark:hover:bg-dark-surface-container-high [&::-webkit-details-marker]:hidden">
          <span className="material-symbols-outlined text-xl" aria-hidden>more_horiz</span>
        </summary>
        <div className="absolute top-full right-0 z-20 min-w-32 rounded-lg border border-outline-variant/25 bg-surface-container-lowest p-1 shadow-sm dark:border-dark-outline-variant dark:bg-dark-surface-container">
          <button type="button" className={menuButton} onClick={() => { closeActions(); onEdit() }}>Edit</button>
          {template.status === 'active' && <button type="button" className={menuButton} onClick={() => { closeActions(); onLifecycle('pause') }}>Pause</button>}
          {template.status === 'paused' && <button type="button" className={menuButton} onClick={() => { closeActions(); onLifecycle('resume') }}>Resume</button>}
          {template.status !== 'ended' && <button type="button" className={`${menuButton} text-error dark:text-error-container`} onClick={() => { closeActions(); onLifecycle('end') }}>End</button>}
        </div>
      </details>
    </li>
  )
}

function TemplateDetail({ template, today, onChanged, onHabitTrackingChanged, onClose, onEdit }: { template: RecurringTemplate; today: string | null; onChanged: () => Promise<void>; onHabitTrackingChanged: (template: RecurringTemplate) => void; onClose: () => void; onEdit: () => void }) {
  const dialog = useRef<HTMLElement>(null)
  useModalFocus(dialog, onClose)
  return (
    <div className="fixed inset-0 z-90 flex justify-end bg-black/25" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
      <aside ref={dialog} role="dialog" aria-modal="true" className="h-full w-full max-w-lg overflow-y-auto bg-surface p-6 shadow-2xl dark:bg-dark-background" aria-label={`Recurring task series ${template.title}`}>
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0"><h2 className="wrap-anywhere font-headline text-2xl font-medium tracking-tight">{template.title}</h2><p className="mt-1 text-xs capitalize text-on-surface-variant">{template.status}</p></div>
          <button type="button" aria-label="Close recurring details" onClick={onClose} className="min-h-11 min-w-11 rounded-full p-2 hover:bg-surface-container-low">×</button>
        </div>
        {template.description ? <p className="mt-5 whitespace-pre-wrap text-sm leading-relaxed text-on-surface-variant">{template.description}</p> : null}
        <dl className="mt-7 grid grid-cols-2 gap-4 rounded-2xl bg-surface-container-low p-4 text-sm dark:bg-dark-surface-container-low">
          <div><dt className="text-xs text-on-surface-variant">Cadence</dt><dd className="mt-1">{template.cadence}</dd></div>
          <div><dt className="text-xs text-on-surface-variant">Starts</dt><dd className="mt-1">{displayDate(template.start_date)}</dd></div>
          <div><dt className="text-xs text-on-surface-variant">Ends</dt><dd className="mt-1">{template.end_date ? displayDate(template.end_date) : template.cycle_limit ? `${template.cycle_limit} cycles` : 'Never'}</dd></div>
        </dl>
        <RecurringHabitTracking key={template.id} template={template} onSaved={onHabitTrackingChanged} />
        {template.preplanning_mode === 'ready_to_plan' ? <section className="mt-8"><h3 className="font-headline text-lg font-light">Pre-planning</h3><p className="mt-3 text-sm">Ready to Plan</p><ContextualHelp title="Pre-planning">Each occurrence enters the queue on its date, without assigning a time.</ContextualHelp></section> : null}
        {template.preplanning_schedule ? (
          <section className="mt-8" aria-labelledby={`preplanning-schedule-${template.id}`}>
            <h3 id={`preplanning-schedule-${template.id}`} className="font-headline text-lg font-light">Recurring Pre-planning Schedule</h3>
            <ul className="mt-3 space-y-2">
              {template.preplanning_schedule.slots.map((slot) => (
                <li key={slot.key} className="rounded-xl bg-surface-container-low px-3 py-2 text-sm dark:bg-dark-surface-container-low">
                  {slot.weekday == null ? '' : `${WEEKDAYS[slot.weekday]} · `}
                  {formatMinuteLabel24(slot.start_minute)}–{formatMinuteLabel24(slot.end_minute)}
                </li>
              ))}
            </ul>
            {template.preplanning_schedule.unavailable_slots?.length ? (
              <div role="status" aria-live="polite" className="mt-3 rounded-xl bg-error-container/20 px-3 py-2 text-sm text-on-error-container">
                <p className="font-medium">Planned slots need attention</p>
                <p>These occurrences could not be placed because the time was occupied. Review their day; today's Tasks can also enter Ready to Plan.</p>
                <ul className="mt-1 space-y-1">
                  {template.preplanning_schedule.unavailable_slots.map((slot) => (
                    <PreplanningConflict key={`${slot.date}-${slot.slot_key}`} slot={slot} today={today} onChanged={onChanged} />
                  ))}
                </ul>
              </div>
            ) : null}
          </section>
        ) : null}
        {template.upcoming.length > 0 && <section className="mt-8"><h3 className="font-headline text-lg font-light">Next five</h3><div className="mt-3 space-y-2">{template.upcoming.map((window) => <div key={window.key} className="rounded-xl bg-surface-container-low px-3 py-2 text-sm dark:bg-dark-surface-container-low">{displayWindow(window.start, window.end)}</div>)}</div></section>}
        {template.current_tasks.length ? <section className="mt-8"><h3 className="font-headline text-lg font-light">Current and overdue tasks</h3><div className="mt-3 space-y-2">{template.current_tasks.map((task) => <Link key={task.id} to={`/battle-plan?task=${task.id}`} className="flex items-center justify-between rounded-xl bg-surface-container-low px-3 py-2 text-sm hover:bg-surface-container-high dark:bg-dark-surface-container-low"><span>{task.title}</span><span className={task.overdue ? 'text-error' : 'text-on-surface-variant'}>{task.overdue ? 'Overdue' : displayDate(task.deadline_date)}</span></Link>)}</div></section> : null}
        <button type="button" className={`${buttonClass} mt-8 bg-primary text-on-primary`} onClick={onEdit}>Edit series</button>
      </aside>
    </div>
  )
}

function PreplanningConflict({ slot, today, onChanged }: { slot: RecurringPreplanningUnavailableSlot; today: string | null; onChanged: () => Promise<void> }) {
  const readiness = useReadinessCoordinator()
  const [busy, setBusy] = useState(false)
  const [added, setAdded] = useState(false)
  const [error, setError] = useState<string | null>(null)
  return <li className="py-2">
    {slot.task_title && <p className="font-medium">{slot.task_title}</p>}
    <p>Unavailable on {displayDate(slot.date)}, {formatMinuteLabel24(slot.start_minute)}–{formatMinuteLabel24(slot.end_minute)}</p>
    <div className="flex flex-wrap gap-3">
      <Link className="inline-flex min-h-11 items-center underline" to={`/day/${slot.date}`}>View day</Link>
      {slot.task_id && (added || (slot.can_add_to_ready ?? slot.date === today)) && <button type="button" disabled={busy || added} className="min-h-11 underline disabled:no-underline" onClick={async () => {
        setBusy(true); setError(null)
        try {
          const result = await api.listBattleTasks('active')
          readiness.observeTasks(result.items)
          const task = result.items.flatMap(item => [item, ...(item.session_tasks ?? [])]).find(item => item.id === slot.task_id)
          if (!task) throw new Error('This occurrence is no longer active. Refresh the series to review it.')
          await readiness.setReadyToPlan(task, true)
          const state = readiness.stateFor(task.id)
          if (state.failure) throw new Error(state.failure.message)
          setAdded(state.confirmed && state.desired && !state.pending)
          await onChanged()
        }
        catch (cause) { setError(errorMessage(cause, 'Could not add this task. Please retry.')) }
        finally { setBusy(false) }
      }}>{busy ? 'Saving…' : added ? 'Added to Ready to Plan' : 'Add to Ready to Plan'}</button>}
    </div>
    {error && <p role="alert">{error}</p>}
  </li>
}

type RecurrencePreset = 'daily' | 'weekdays' | 'weekly' | 'monthly' | 'custom' | 'day' | 'week' | 'month'

const SCHEDULE_PRESETS: Array<{ id: RecurrencePreset; label: string }> = [
  { id: 'daily', label: 'Daily' },
  { id: 'weekdays', label: 'Weekdays' },
  { id: 'weekly', label: 'Weekly' },
  { id: 'monthly', label: 'Monthly' },
  { id: 'custom', label: 'Custom…' },
]

const QUOTA_PRESETS: Array<{ id: RecurrencePreset; label: string }> = [
  { id: 'day', label: 'Per day' },
  { id: 'week', label: 'Per week' },
  { id: 'month', label: 'Per month' },
]

const recurringFieldClass = 'w-full rounded-[10px] border border-[var(--task-detail-input-border)] bg-[var(--task-detail-input-surface)] px-3 py-[9px] text-sm text-[var(--task-detail-primary)] outline-none transition-colors duration-120 ease-out hover:border-[var(--task-detail-input-hover)] focus-visible:border-[var(--task-detail-input-hover)] focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)]'

function weekdayIndexForIsoDate(value: string) {
  const [year, month, dayOfMonth] = value.split('-').map(Number)
  const day = new Date(Date.UTC(year, month - 1, dayOfMonth)).getUTCDay()
  return day === 0 ? 6 : day - 1
}

function dayOfMonthForIsoDate(value: string) {
  return Number(value.slice(8, 10))
}

type PreplanningSlotDraft = {
  key?: string
  weekday: number | null
  start: string
  end: string
}

function initialPreplanningSlots(template: RecurringTemplate | null): PreplanningSlotDraft[] {
  return (template?.preplanning_schedule?.slots ?? []).map((slot) => ({
    key: slot.key,
    weekday: slot.weekday,
    start: formatMinuteLabel24(slot.start_minute),
    end: formatMinuteLabel24(slot.end_minute),
  }))
}

function initialPreset(mode: RecurrenceMode, frequency: RecurrenceFrequency, interval: number, weekdays: number[]): RecurrencePreset {
  if (mode === 'quota') return frequency === 'daily' ? 'day' : frequency === 'monthly' ? 'month' : 'week'
  if (interval !== 1) return 'custom'
  if (frequency === 'daily') return 'daily'
  if (frequency === 'monthly') return 'monthly'
  if (weekdays.length === 5 && weekdays.every((day, index) => day === index)) return 'weekdays'
  return 'weekly'
}

function recurrenceSummary({
  mode, frequency, interval, weekdays, monthDay, quotaCount, startDate, ending,
}: {
  mode: RecurrenceMode
  frequency: RecurrenceFrequency
  interval: number
  weekdays: number[]
  monthDay: number
  quotaCount: number
  startDate: string
  ending: 'never' | 'date' | 'cycles'
}) {
  const start = startDate ? displayDate(startDate) : 'the selected date'
  const endingText = ending === 'never' ? 'forever' : ending === 'date' ? 'until an end date' : 'for a set number of cycles'
  const unit = frequency === 'daily' ? 'day' : frequency === 'weekly' ? 'week' : 'month'

  if (mode === 'quota') {
    const cadence = quotaCount === 1 ? 'Once' : `${quotaCount} times`
    return `${cadence} per calendar ${unit}, starting ${start}, ${endingText}.`
  }

  let cadence = interval === 1 ? `Every ${unit}` : `Every ${interval} ${unit}s`
  if (frequency === 'weekly' && weekdays.length > 0) cadence += ` on ${weekdays.map((day) => WEEKDAYS[day]).join(', ')}`
  if (frequency === 'monthly') cadence += ` on day ${monthDay}`
  return `${cadence}, starting ${start}, ${endingText}.`
}

export function TemplateForm({ initialMode, template, applicationToday, onClose, onSaved, ...context }: {
  initialMode: RecurrenceMode
  template: RecurringTemplate | null
  applicationToday: string
  onClose: () => void
  onSaved: (template: RecurringTemplate) => Promise<void>
} & ({ habit: true } | {
  habit?: false
  taskTypes: TaskType[]
  onCreateTaskTypePath: (path: string) => Promise<TaskType>
})) {
  const habit = context.habit
  const heading = habit ? (template ? 'Edit habit' : 'New habit') : (template ? template.title : 'New recurring task')
  const initialTracking = template?.track_as_habit ?? Boolean(habit)
  const [mode, setMode] = useState<RecurrenceMode>(initialMode)
  const [creationId] = useState(() => crypto.randomUUID())
  const [title, setTitle] = useState(template?.title ?? '')
  const [description, setDescription] = useState(template?.description ?? '')
  const [pendingPath, setPendingPath] = useState<string>()
  const [taskTypeId, setTaskTypeId] = useState(template ? template.task_type_id?.toString() ?? '' : undefined)
  const [urgency, setUrgency] = useState<PriorityLevel | null>(template?.urgency ?? null)
  const [importance, setImportance] = useState<PriorityLevel | null>(template?.importance ?? null)
  const [frequency, setFrequency] = useState<RecurrenceFrequency>(template?.frequency ?? 'daily')
  const [interval, setInterval] = useState(template?.interval ?? 1)
  const [weekdays, setWeekdays] = useState<number[]>(template?.weekdays ?? [weekdayIndexForIsoDate(applicationToday)])
  const [monthDay, setMonthDay] = useState(template?.month_day ?? dayOfMonthForIsoDate(applicationToday))
  const [quotaCount, setQuotaCount] = useState(template?.quota_count ?? 3)
  const [startDate, setStartDate] = useState(template?.start_date ?? applicationToday)
  const [ending, setEnding] = useState<'never' | 'date' | 'cycles'>(template?.end_date ? 'date' : template?.cycle_limit ? 'cycles' : 'never')
  const [endDate, setEndDate] = useState(template?.end_date ?? '')
  const [cycleLimit, setCycleLimit] = useState(template?.cycle_limit ?? 10)
  const initialChecklist = template ? scheduledChecklistItems(template).map((item) => item.title).join('\n') : ''
  const [checklist, setChecklist] = useState(initialChecklist)
  const needsSchedule = !template && Boolean(checklist.trim())
  const [trackAsHabit, setTrackAsHabit] = useState(initialTracking)
  const [keepUnfinishedOverdue, setKeepUnfinishedOverdue] = useState(template?.keep_unfinished_overdue ?? false)
  const initialPreplanningMode = template?.preplanning_mode ?? (template?.preplanning_schedule ? 'planned_time' : 'none')
  const [preplanningMode, setPreplanningMode] = useState(initialPreplanningMode)
  const [preplanningSlots, setPreplanningSlots] = useState<PreplanningSlotDraft[]>(
    () => initialPreplanningSlots(template),
  )
  const [preview, setPreview] = useState<RecurrencePreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const dialog = useRef<HTMLFormElement>(null)
  const [preset, setPreset] = useState<RecurrencePreset>(() => initialPreset(
    initialMode,
    template?.frequency ?? 'daily',
    template?.interval ?? 1,
    template?.weekdays ?? [weekdayIndexForIsoDate(applicationToday)],
  ))

  const isDirty = useMemo(() => (
    mode !== initialMode
    || title !== (template?.title ?? '')
    || description !== (template?.description ?? '')
    || (taskTypeId ?? '') !== (template?.task_type_id ? String(template.task_type_id) : '')
    || urgency !== (template?.urgency ?? null)
    || importance !== (template?.importance ?? null)
    || frequency !== (template?.frequency ?? 'daily')
    || interval !== (template?.interval ?? 1)
    || JSON.stringify(weekdays) !== JSON.stringify(template?.weekdays ?? [weekdayIndexForIsoDate(applicationToday)])
    || monthDay !== (template?.month_day ?? dayOfMonthForIsoDate(applicationToday))
    || quotaCount !== (template?.quota_count ?? 3)
    || startDate !== (template?.start_date ?? applicationToday)
    || ending !== (template?.end_date ? 'date' : template?.cycle_limit ? 'cycles' : 'never')
    || endDate !== (template?.end_date ?? '')
    || cycleLimit !== (template?.cycle_limit ?? 10)
    || checklist !== initialChecklist
    || trackAsHabit !== initialTracking
    || keepUnfinishedOverdue !== (template?.keep_unfinished_overdue ?? false)
    || preplanningMode !== initialPreplanningMode
    || JSON.stringify(preplanningSlots) !== JSON.stringify(initialPreplanningSlots(template))
  ), [applicationToday, checklist, cycleLimit, description, endDate, ending, frequency, importance, initialChecklist, initialMode, initialTracking, interval, keepUnfinishedOverdue, mode, monthDay, preplanningMode, initialPreplanningMode, preplanningSlots, quotaCount, startDate, taskTypeId, template, title, trackAsHabit, urgency, weekdays])

  const requestClose = useCallback(() => {
    if (saving) return
    if (isDirty && !window.confirm('Discard your unsaved changes?')) return
    onClose()
  }, [saving, isDirty, onClose])
  useModalFocus(dialog, requestClose)

  const rule = useMemo<RecurrenceRuleWrite>(() => ({
    mode, frequency, interval: mode === 'quota' ? 1 : interval,
    weekdays: mode === 'scheduled' && frequency === 'weekly' ? weekdays : [],
    month_day: mode === 'scheduled' && frequency === 'monthly' ? monthDay : null,
    quota_count: mode === 'quota' ? quotaCount : null,
    start_date: startDate,
    end_date: ending === 'date' ? endDate || null : null,
    cycle_limit: ending === 'cycles' ? cycleLimit : null,
  }), [mode, frequency, interval, weekdays, monthDay, quotaCount, startDate, ending, endDate, cycleLimit])

  const [initialRule] = useState(rule)
  useEffect(() => {
    if (!startDate || (frequency === 'weekly' && mode === 'scheduled' && weekdays.length === 0) || (ending === 'date' && !endDate)) { setPreview(null); return }
    let active = true
    const timer = window.setTimeout(() => {
      void api.previewRecurrence(rule).then((value) => { if (active) setPreview(value) }).catch(() => { if (active) setPreview(null) })
    }, 180)
    return () => { active = false; window.clearTimeout(timer) }
  }, [rule, startDate, frequency, mode, weekdays.length, ending, endDate])

  const switchMode = (nextMode: RecurrenceMode) => {
    if (template || nextMode === mode || (nextMode === 'quota' && needsSchedule)) return
    setMode(nextMode)
    setInterval(1)
    if (nextMode === 'scheduled') {
      setFrequency('daily')
      setPreset('daily')
    } else {
      setFrequency('weekly')
      setPreset('week')
    }
  }

  const choosePreset = (nextPreset: RecurrencePreset) => {
    setPreset(nextPreset)
    if (nextPreset === 'custom') return
    setInterval(1)
    if (nextPreset === 'daily' || nextPreset === 'day') setFrequency('daily')
    if (nextPreset === 'weekly' || nextPreset === 'weekdays' || nextPreset === 'week') setFrequency('weekly')
    if (nextPreset === 'monthly' || nextPreset === 'month') setFrequency('monthly')
    if (nextPreset === 'weekdays') setWeekdays([0, 1, 2, 3, 4])
    if (nextPreset === 'weekly' && weekdays.length === 0) setWeekdays([weekdayIndexForIsoDate(applicationToday)])
  }

  const summary = recurrenceSummary({
    mode, frequency, interval, weekdays, monthDay, quotaCount, startDate, ending,
  })
  const minuteForTime = (value: string, endOfDay = false) => {
    const [hour, minute] = value.split(':').map(Number)
    if (endOfDay && hour === 0 && minute === 0) return 24 * 60
    return hour * 60 + minute
  }
  const scheduleSlots = (mode === 'scheduled' && preplanningMode === 'planned_time' ? preplanningSlots : []).map((slot) => ({
    ...(slot.key ? { key: slot.key } : {}),
    start_minute: minuteForTime(slot.start),
    end_minute: minuteForTime(slot.end, true),
    weekday: frequency === 'weekly'
      ? (slot.weekday != null && weekdays.includes(slot.weekday) ? slot.weekday : weekdays[0] ?? null)
      : null,
  }))
  const invalidSlot = scheduleSlots.some((slot) => (
    !Number.isFinite(slot.start_minute)
    || !Number.isFinite(slot.end_minute)
    || slot.end_minute - slot.start_minute < 30
  ))
  const overlappingSlots = scheduleSlots.some((slot, index) => scheduleSlots.slice(index + 1).some((other) => (
    slot.weekday === other.weekday
    && slot.start_minute < other.end_minute
    && other.start_minute < slot.end_minute
  )))
  const needsSlotEdit = habit && scheduleSlots.some((slot, index) =>
    slot.weekday !== (preplanningSlots[index].weekday ?? null))
  const preplanningError = needsSlotEdit
    ? 'This repeat change moves planned time. Open the habit by name and choose Edit series to adjust its planned blocks.'
    : mode === 'scheduled' && preplanningMode === 'planned_time' && scheduleSlots.length === 0
    ? 'Add a Planned Block slot.' : invalidSlot
    ? 'A Planned Block must end at least 30 minutes after it starts.'
    : overlappingSlots ? 'Recurring Pre-planning Schedule slots cannot overlap.' : null
  const updatePreplanningSlot = (index: number, changes: Partial<PreplanningSlotDraft>) => {
    setPreplanningSlots((slots) => slots.map((slot, slotIndex) => (
      slotIndex === index ? { ...slot, ...changes } : slot
    )))
  }
  const addPreplanningSlot = () => setPreplanningSlots((slots) => [...slots, {
    weekday: frequency === 'weekly' ? weekdays[0] ?? null : null,
    start: '09:00',
    end: '10:00',
  }])

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (saving || !title.trim() || preplanningError) return
    setSaving(true)
    setError(null)
    try {
      const currentPreview = await api.previewRecurrence(rule)
      let confirmBackfill = false
      if (!template && currentPreview.past_cycles > 0) {
        confirmBackfill = window.confirm(`This will backfill ${currentPreview.past_cycles} past cycles (${currentPreview.past_tasks} tasks). Continue?`)
        if (!confirmBackfill) return
      }
      const body: RecurringTemplateWrite = {
        ...rule, title: title.trim(), description,
        ...(pendingPath ? { task_type_path: pendingPath } : taskTypeId === undefined ? {} : { task_type_id: taskTypeId ? Number(taskTypeId) : null }),
        urgency, importance,
        ...(!template || trackAsHabit !== (template.track_as_habit ?? false) ? { track_as_habit: trackAsHabit } : {}),
        confirm_backfill: confirmBackfill,
        keep_unfinished_overdue: mode === 'scheduled' && keepUnfinishedOverdue,
        ...(mode === 'scheduled' ? {
          ...(!template || checklist !== initialChecklist ? {
            checklist_titles: checklist.split('\n').map((value) => value.trim()).filter(Boolean),
          } : {}),
          preplanning_mode: preplanningMode,
          preplanning_schedule: scheduleSlots.length ? { slots: scheduleSlots } : null,
        } : {}),
      }
      const patchBody: Partial<RecurringTemplateWrite> = habit && template
        ? {
            ...Object.fromEntries(Object.entries(rule).filter(([key, value]) =>
              JSON.stringify(value) !== JSON.stringify(initialRule[key as keyof RecurrenceRuleWrite]))),
            ...(body.title !== template.title ? { title: body.title } : {}),
            track_as_habit: body.track_as_habit,
          }
        : { ...body }
      if (template && (template.task_type_id ?? null) === body.task_type_id) delete patchBody.task_type_id
      delete patchBody.mode
      const saved = template
        ? await api.patchRecurringTemplate(template.id, patchBody)
        : await api.createRecurringTemplate({ ...body, creation_id: creationId })
      await onSaved(saved)
    } catch (cause) {
      setError(errorMessage(cause, 'Could not save the recurring task. Your changes are kept; try again.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="fixed inset-0 z-100 flex items-center justify-center overflow-hidden bg-black/35 p-3" onMouseDown={(event) => { if (event.target === event.currentTarget) requestClose() }}>
      <form ref={dialog} role="dialog" aria-modal="true" aria-busy={saving} aria-label={template && !habit ? `Edit ${template.title}` : heading} onSubmit={(event) => void submit(event)} className="task-detail-dialog max-h-[94vh] w-full max-w-[640px] overflow-y-auto rounded-3xl border border-[var(--task-detail-border)] bg-surface text-[var(--task-detail-primary)] shadow-[var(--task-detail-shadow)] dark:bg-dark-background">
        <fieldset disabled={saving} className="contents">
        <header className="flex items-start justify-between gap-4 px-5 pt-[26px] pb-[18px] sm:px-7">
          <div>
            <p className="font-label text-[11px] uppercase tracking-[0.18em] text-[var(--task-detail-muted)]">{habit ? 'Habits' : 'Recurring task series'}</p>
            <h2 className="mt-2 wrap-anywhere font-headline text-2xl font-medium tracking-tight">{heading}</h2>
          </div>
          <button type="button" aria-label={habit ? 'Close habit form' : 'Close recurring form'} onClick={requestClose} className="min-h-11 min-w-11 border-0 bg-transparent p-1.5 text-[var(--task-detail-secondary)] transition-colors duration-120 ease-out hover:text-[var(--task-detail-primary)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)]">
            <span className="material-symbols-outlined text-[20px]" aria-hidden>close</span>
          </button>
        </header>

        <div role="radiogroup" aria-label="Recurrence mode" aria-disabled={Boolean(template)} className="mx-5 mb-[22px] flex w-fit gap-1 rounded-full bg-[var(--task-detail-track)] p-1 sm:mx-7">
          {([
            ['scheduled', 'On a schedule'],
            ['quota', 'Times per period'],
          ] as const).map(([value, label]) => {
            const selected = mode === value
            const blocked = value === 'quota' && needsSchedule
            return (
              <button key={value} type="button" role="radio" aria-checked={selected} disabled={Boolean(template) || blocked}
                aria-describedby={blocked ? 'quota-checklist-hint' : undefined} onClick={() => switchMode(value)} className={`rounded-full border-0 px-4 py-[7px] text-[13px] transition-colors duration-120 ease-out focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)] disabled:cursor-default ${selected ? 'bg-[var(--task-detail-input-surface)] font-medium text-[var(--task-detail-primary)] shadow-[0_1px_2px_rgba(45,52,53,0.08)]' : 'bg-transparent font-normal text-[var(--task-detail-muted)] enabled:hover:text-[var(--task-detail-primary)]'}`}>
                {label}
              </button>
            )
          })}
        </div>

        {needsSchedule && <p id="quota-checklist-hint" className="mx-5 -mt-3 mb-5 text-sm text-[var(--task-detail-muted)] sm:mx-7">
          Checklist items need a schedule. Clear the checklist to choose Times per period.
        </p>}
        {error ? <div role="alert" className="mx-5 mb-5 rounded-xl bg-error-container/20 px-4 py-3 text-sm text-on-error-container sm:mx-7">{error}</div> : null}

        <section className="border-t border-[var(--task-detail-divider)] px-5 py-[18px] sm:px-7 sm:py-[22px]">
          <SectionHeading>{habit ? 'Habit name' : 'The task'}</SectionHeading>
          <input autoFocus required aria-label={habit ? 'Habit name' : 'Title'} placeholder={habit ? 'e.g. Meditate' : 'Untitled recurring task'} value={title} onChange={(event) => setTitle(event.target.value)} className="w-full border-0 bg-transparent p-0 font-headline text-2xl font-light tracking-[-0.02em] text-[var(--task-detail-primary)] outline-none placeholder:text-[var(--task-detail-title-placeholder)]" />
          {habit ? (
            <p className="mt-2 text-sm text-[var(--task-detail-muted)]">
              {template ? 'Changes also apply to the recurring task.' : 'This habit also appears in Recurring Tasks.'}
            </p>
          ) : <>
            <textarea rows={2} aria-label="Description" placeholder="Notes and context" value={description} onChange={(event) => setDescription(event.target.value)} className="mt-3.5 w-full resize-y border-0 border-l-2 border-l-[var(--color-outline-variant)] bg-transparent py-0.5 pr-0 pl-3.5 text-sm leading-[1.7] text-[var(--task-detail-primary)] outline-none placeholder:text-[var(--task-detail-muted)]" />
            <div className="mt-[18px] grid gap-3.5 sm:grid-cols-2">
              <TaskTypePathCombobox
                key={template?.id ?? "new"} pendingPath={pendingPath} onPendingPath={template ? undefined : setPendingPath} automatic={taskTypeId === undefined} recommendationName={title} recommendationEnabled={!saving}
                label="Task type"
                allowUnset
                taskTypes={context.taskTypes}
                valueTaskTypeId={taskTypeId ? Number(taskTypeId) : null}
                onSelectTaskTypeId={(id) => setTaskTypeId(id == null ? '' : String(id))}
                onCreateTaskTypePath={context.onCreateTaskTypePath}
              />
            </div>
          </>}
        </section>

        <section className="border-t border-[var(--task-detail-divider)] px-5 py-[18px] sm:px-7 sm:py-[22px]">
          <SectionHeading>{mode === 'scheduled' ? 'The schedule' : 'The quota'}</SectionHeading>
          <div className="flex flex-wrap gap-2">
            {(mode === 'scheduled' ? SCHEDULE_PRESETS : QUOTA_PRESETS).map((item) => {
              const selected = preset === item.id
              return (
                <button key={item.id} type="button" aria-pressed={selected} onClick={() => choosePreset(item.id)} className={`rounded-full px-3.5 py-[7px] text-[13px] transition-colors duration-120 ease-out focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)] ${selected ? 'border border-transparent bg-[var(--task-detail-selected)] text-[var(--task-detail-primary)]' : 'border border-[var(--task-detail-border)] bg-transparent text-[var(--task-detail-secondary)] hover:border-[var(--task-detail-input-hover)] hover:text-[var(--task-detail-primary)]'}`}>
                  {item.label}
                </button>
              )
            })}
          </div>

          <div className="mt-4 grid gap-3.5 sm:grid-cols-3">
            {mode === 'scheduled' ? (
              <Field label="Every">
                <div className="flex items-center gap-2">
                  <input aria-label="Interval" type="number" min={1} value={interval} onChange={(event) => { setInterval(Number(event.target.value)); setPreset('custom') }} className={recurringFieldClass} />
                  <span className="text-[13px] text-[var(--task-detail-muted)]">{{ daily: 'days', weekly: 'weeks', monthly: 'months' }[frequency]}</span>
                </div>
              </Field>
            ) : (
              <Field label="Times per period">
                <div className="flex items-center gap-2">
                  <input aria-label="Times per period" type="number" min={1} max={100} value={quotaCount} onChange={(event) => setQuotaCount(Number(event.target.value))} className={recurringFieldClass} />
                  <span className="text-[13px] text-[var(--task-detail-muted)]">times</span>
                </div>
              </Field>
            )}
            <Field label="Starts"><CalendarDateField label="Start date" required value={startDate} onChange={setStartDate} className={recurringFieldClass} /></Field>
            <Select label="Ends" ariaLabel="Ending" value={ending} onChange={(value) => setEnding(value as typeof ending)}><option value="never">Never</option><option value="date">On date</option><option value="cycles">After cycles</option></Select>
            {ending === 'date' ? <Field label="Inclusive end date"><CalendarDateField label="Inclusive end date" required minIso={startDate} value={endDate} onChange={setEndDate} className={recurringFieldClass} /></Field> : null}
            {ending === 'cycles' ? <Field label="Cycle limit"><input aria-label="Cycle limit" type="number" min={1} value={cycleLimit} onChange={(event) => setCycleLimit(Number(event.target.value))} className={recurringFieldClass} /></Field> : null}
          </div>

          {mode === 'scheduled' && frequency === 'weekly' ? (
            <fieldset className="mt-4 border-0 p-0">
              <legend className="mb-2 p-0 text-xs text-[var(--task-detail-muted)]">Weekdays</legend>
              <div className="flex flex-wrap gap-2">
                {WEEKDAYS.map((day, index) => {
                  const selected = weekdays.includes(index)
                  return (
                    <button key={day} type="button" aria-label={day} aria-pressed={selected} onClick={() => { setWeekdays((current) => current.includes(index) ? current.filter((value) => value !== index) : [...current, index].sort()); setPreset('custom') }} className={`size-[38px] rounded-[10px] text-xs transition-colors duration-120 ease-out focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)] ${selected ? 'border border-transparent bg-primary text-on-primary' : 'border border-[var(--task-detail-border)] bg-transparent text-[var(--task-detail-secondary)] hover:border-[var(--task-detail-input-hover)] hover:text-[var(--task-detail-primary)]'}`}>
                      {day.slice(0, 1)}
                    </button>
                  )
                })}
              </div>
            </fieldset>
          ) : null}

          {mode === 'scheduled' && frequency === 'monthly' ? (
            <div className="mt-4 max-w-56">
              <Field label="Day of month">
                <input aria-label="Day of month" type="number" min={1} max={31} value={monthDay} onChange={(event) => setMonthDay(Number(event.target.value))} className={recurringFieldClass} />
              </Field>
              <ContextualHelp title="Day of month">Short months use their final day.</ContextualHelp>
            </div>
          ) : null}

          {!habit && mode === 'scheduled' ? (
            <label className="mt-4 flex cursor-pointer items-start gap-3 rounded-xl border border-[var(--task-detail-border)] p-3.5">
              <input
                type="checkbox"
                checked={keepUnfinishedOverdue}
                onChange={(event) => setKeepUnfinishedOverdue(event.target.checked)}
                className="mt-0.5"
              />
              <span>
                <span className="block text-sm text-[var(--task-detail-primary)]">Keep unfinished occurrences overdue</span>

              </span>
            </label>
          ) : null}
          {!habit && mode === 'scheduled' ? <ContextualHelp title="Unfinished occurrences">After its recurrence period, unfinished work leaves current work unless kept overdue or linked to a future Planned Block.</ContextualHelp> : null}

          {!habit && mode === 'scheduled' ? (
            <div className="mt-4 rounded-xl border border-[var(--task-detail-border)] p-3.5">
              <Select label="Pre-planning" value={preplanningMode} onChange={(value) => {
                const destination = value as typeof preplanningMode
                setPreplanningMode(destination)
                if (destination === 'planned_time' && preplanningSlots.length === 0) addPreplanningSlot()
              }}>
                <option value="none">No pre-planning</option>
                <option value="ready_to_plan">Ready to Plan</option>
                <option value="planned_time">Planned time</option>
              </Select>
              <ContextualHelp title="Pre-planning">
                {preplanningMode === 'ready_to_plan'
                  ? 'Add each occurrence to Ready to Plan on its date, without assigning a time.'
                  : preplanningMode === 'planned_time'
                    ? 'Create attached Planned Blocks in the existing seven-day horizon.'
                    : 'Create occurrences without adding them to the queue or assigning a time.'}
              </ContextualHelp>
              {preplanningMode === 'planned_time' ? (
                <div className="mt-3 space-y-3">
                  {preplanningSlots.map((slot, index) => {
                    const suffix = index === 0 ? '' : ` ${index + 1}`
                    const effectiveWeekday = slot.weekday != null && weekdays.includes(slot.weekday)
                      ? slot.weekday : weekdays[0] ?? null
                    return (
                      <div key={slot.key ?? `new-${index}`} className="grid gap-3 rounded-xl bg-surface-container-low p-3 sm:grid-cols-2 dark:bg-dark-surface-container-low">
                        {frequency === 'weekly' ? (
                          <Select
                            label={`Pre-planning weekday${suffix}`}
                            value={String(effectiveWeekday ?? '')}
                            onChange={(value) => updatePreplanningSlot(index, { weekday: Number(value) })}
                          >
                            {weekdays.map((weekday) => <option key={weekday} value={weekday}>{WEEKDAYS[weekday]}</option>)}
                          </Select>
                        ) : null}
                        <Field label="Starts">
                          <input aria-label={`Pre-planning start${suffix}`} type="time" value={slot.start} onChange={(event) => updatePreplanningSlot(index, { start: event.target.value })} className={recurringFieldClass} />
                        </Field>
                        <Field label="Ends">
                          <input aria-label={`Pre-planning end${suffix}`} type="time" value={slot.end} onChange={(event) => updatePreplanningSlot(index, { end: event.target.value })} className={recurringFieldClass} />
                        </Field>
                        <button type="button" aria-label={`Remove pre-planning slot ${index + 1}`} className={`${buttonClass} justify-self-start px-2.5 py-1.5 text-xs text-error`} onClick={() => setPreplanningSlots((slots) => slots.filter((_, slotIndex) => slotIndex !== index))}>Remove slot</button>
                      </div>
                    )
                  })}
                  <button type="button" className={`${buttonClass} border border-[var(--task-detail-border)]`} onClick={addPreplanningSlot}>Add Planned Block slot</button>
                  {preplanningError ? <p role="alert" className="text-xs text-error">{preplanningError}</p> : null}
                </div>
              ) : null}
            </div>
          ) : null}

          <div className="mt-4 flex items-start gap-2 text-sm leading-[1.6] text-[var(--task-detail-primary)]">
            <span className="material-symbols-outlined mt-0.5 text-[18px] text-[var(--task-detail-muted)]" aria-hidden>event_repeat</span>
            <div>
              <p>{summary}</p>
              {habit && preplanningError && <p role="alert" className="mt-1 text-xs text-error">{preplanningError}</p>}
              {preview && preview.past_cycles > 0 && <p className="mt-1 text-xs text-[var(--task-detail-muted)]">
                {template ? 'Earlier tasks won’t be created when you edit a series.'
                  : `${preview.past_cycles} past cycles (${preview.past_tasks} tasks) will be backfilled — you'll be asked to confirm.`}
              </p>}
            </div>
          </div>
        </section>

        {habit && template?.track_as_habit && (
          <label className="mx-7 mb-5 flex items-start gap-3 text-sm">
            <input type="checkbox" className="mt-1" checked={trackAsHabit} onChange={event => setTrackAsHabit(event.target.checked)} />
            <span>Track as habit
              <span className="block text-xs text-[var(--task-detail-muted)]">Turning this off keeps the recurring task and its history.{initialChecklist && ' It also stops tracking all checklist items.'}</span>
            </span>
          </label>
        )}
        {!habit && (
          <section className="border-t border-[var(--task-detail-divider)] px-5 py-[18px] sm:px-7 sm:py-[22px]">
            <SectionHeading>{mode === 'scheduled' ? 'Priority & checklist' : 'Priority'}</SectionHeading>
            <div className="flex items-center justify-between gap-4 border-b border-[var(--task-detail-divider)] py-2.5">
              <span className="text-[13px] text-[var(--task-detail-muted)]">Urgency</span>
              <PriorityControl label="Urgency" value={urgency} onChange={setUrgency} />
            </div>
            <div className="flex items-center justify-between gap-4 py-2.5">
              <span className="text-[13px] text-[var(--task-detail-muted)]">Importance</span>
              <PriorityControl label="Importance" value={importance} onChange={setImportance} />
            </div>
            {mode === 'scheduled' ? (
              <textarea rows={3} aria-label="Checklist (one title per line)" placeholder="One checklist item per line" value={checklist} onChange={(event) => setChecklist(event.target.value)} className={`${recurringFieldClass} mt-3.5 resize-y leading-[1.7]`} />
            ) : <p className="mt-3.5 text-xs text-[var(--task-detail-muted)]">Checklists are available on scheduled recurring tasks only.</p>}
            <label className="mt-4 flex min-h-11 w-fit cursor-pointer items-center gap-2 text-sm">
              <input type="checkbox" checked={trackAsHabit} onChange={(event) => setTrackAsHabit(event.target.checked)} />
              Track as habit
            </label>
            {mode === 'scheduled' && <p className="text-xs text-[var(--task-detail-muted)]">Turning this on also tracks checklist items.</p>}
          </section>
        )}

        <footer className="flex items-center justify-end gap-2.5 border-t border-[var(--task-detail-divider)] px-5 py-[18px] sm:px-7">
          <button type="button" className="border-0 bg-transparent px-2 py-[9px] text-[13px] text-[var(--task-detail-secondary)] transition-colors duration-120 ease-out hover:text-[var(--task-detail-primary)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)]" onClick={requestClose}>Cancel</button>
          <button type="submit" disabled={saving || !title.trim() || Boolean(preplanningError)} className="rounded-[10px] bg-primary px-5 py-[9px] text-[13px] font-medium text-on-primary transition-colors duration-120 ease-out hover:bg-primary-dim focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--task-detail-secondary)] disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-primary">{saving ? 'Saving…' : template ? 'Save changes' : habit ? 'Create habit' : 'Create recurrence'}</button>
        </footer>
        </fieldset>
      </form>
    </div>
  )
}

function SectionHeading({ children }: { children: React.ReactNode }) {
  return <h3 className="mb-3.5 font-label text-[11px] uppercase tracking-[0.18em] text-[var(--task-detail-muted)]">{children}</h3>
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label><span className="mb-1.5 block text-xs text-[var(--task-detail-muted)]">{label}</span>{children}</label>
}

function Select({ label, ariaLabel, value, unset = false, onChange, children }: { label: string; ariaLabel?: string; value: string; unset?: boolean; onChange: (value: string) => void; children: React.ReactNode }) {
  return (
    <Field label={label}>
      <select aria-label={ariaLabel ?? label} value={value} onChange={(event) => onChange(event.target.value)} className={`task-detail-select ${recurringFieldClass} appearance-none pr-9 ${unset ? 'text-[var(--task-detail-secondary)]' : ''}`}>{children}</select>
    </Field>
  )
}
