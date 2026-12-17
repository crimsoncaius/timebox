import { SubtaskTitle } from './SubtaskTitle'
import { useCallback, useRef, useState } from 'react'
import { OptimisticSortingPlugin } from '@dnd-kit/dom/sortable'
import { KeyboardSensor, PointerSensor } from '@dnd-kit/react'
import { useSortable } from '@dnd-kit/react/sortable'
import {
  deadlineBadge,
  plannedDateSummary,
  type DeadlineBadge as DeadlineBadgeValue,
  type PlannedDateSummary as PlannedDateSummaryValue,
} from '../../lib/battlePlan'
import type { BattleTask, PriorityLevel, TaskStatus } from '../../lib/api'
import { formatTaskTypePathParts } from '../../lib/taskTypePaths'
import { ReadinessFailureNotice } from '../readiness/ReadinessFailureNotice'

const cardSensors = [
  PointerSensor,
  KeyboardSensor.configure({
    keyboardCodes: {
      ...KeyboardSensor.defaults.keyboardCodes,
      start: ['Space'],
    },
  }),
]
const priorityArrows: Record<PriorityLevel, string> = { high: '↑', medium: '–', low: '↓' }
const iconAction = 'inline-grid size-7 shrink-0 place-items-center rounded-md text-on-surface-variant hover:bg-surface-container focus-visible:outline-2 focus-visible:outline-accent'

type CardProps = {
  onMoveProject: (task: BattleTask) => void
  task: BattleTask
  view: 'board' | 'list'
  readinessPending: boolean
  index: number
  column: TaskStatus
  timezone: string
  serverNowIso: string
  onOpen: (id?: number) => void
  onRenameSubtask: (id: number, title: string) => Promise<void>
  onAddSubtask: (parentId: number, title: string) => Promise<void>
  onSetSubtaskChecked: (id: number, checked: boolean) => Promise<void>
  onToggleReady: (id: number, ready: boolean) => Promise<void>
  onSetTaskCompletion: (id: number, completed: boolean) => Promise<void>
}

// Keep searchable headings and keyboard targets in document order. Register
// the full sortable card near the viewport, then retain its draft while scrolling.
const pendingCards = new WeakMap<Element, () => void>()
let cardObserver: IntersectionObserver | undefined

export function BattlePlanCard(props: CardProps) {
  const { task, index, readinessPending, view, onOpen } = props
  const [loaded, setLoaded] = useState(() => index < 24 || typeof IntersectionObserver === 'undefined')
  const transferFocus = useRef(false)
  const observe = useCallback((node: HTMLElement | null) => {
    if (!node) return
    const observer = cardObserver ??= new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (entry.isIntersecting) pendingCards.get(entry.target)?.()
      }
    }, { rootMargin: '640px' })
    pendingCards.set(node, () => setLoaded(true))
    observer.observe(node)
    return () => {
      observer.unobserve(node)
      pendingCards.delete(node)
    }
  }, [])
  if (loaded || readinessPending) {
    return <SortableCard {...props} transferFocus={transferFocus} />
  }
  return (
    <article
      ref={observe}
      data-task-id={task.id}
      tabIndex={0}
      aria-label={cardLabel(task)}
      onPointerDown={event => event.preventDefault()}
      onFocus={() => {
        transferFocus.current = true
        setLoaded(true)
      }}
      onClick={() => onOpen()}
      className={view === 'list' ? 'min-h-10 px-2' : 'min-h-[82px] px-2.5 pt-2'}
    >
      <h3 className="line-clamp-2 text-sm font-medium">{task.title}</h3>
    </article>
  )
}

function SortableCard({
  transferFocus,
  task,
  view,
  readinessPending,
  index,
  column,
  timezone,
  serverNowIso,
  onOpen,
  onAddSubtask,
  onRenameSubtask,
  onSetSubtaskChecked,
  onToggleReady,
  onSetTaskCompletion,
  onMoveProject,
}: CardProps & { transferFocus: React.RefObject<boolean> }) {
  const isCompleted = task.status === 'completed'
  const list = view === 'list'
  const { ref, isDragging } = useSortable({
    id: task.id,
    index,
    group: column,
    type: 'battle-task',
    accept: 'battle-task',
    sensors: cardSensors,
    // React owns cross-column placement. Optimistic DOM reparenting can make
    // React remove a card from the wrong column after a successful drop.
    plugins: (defaults) => defaults.filter((plugin) => plugin !== OptimisticSortingPlugin),
    disabled: isCompleted,
  })
  const attach = useCallback((node: HTMLElement | null) => {
    ref(node)
    if (node && transferFocus.current) {
      transferFocus.current = false
      node.focus({ preventScroll: true })
    }
  }, [ref, transferFocus])
  const [subtasksOpen, setSubtasksOpen] = useState(false)
  const [subtaskTitle, setSubtaskTitle] = useState('')
  const [addingSubtask, setAddingSubtask] = useState(false)
  const [busySubtaskId, setBusySubtaskId] = useState<number | null>(null)
  const [changingCompletion, setChangingCompletion] = useState(false)
  const due = deadlineBadge(task, serverNowIso, timezone)
  const planned = plannedDateSummary(task.planned_dates, serverNowIso, timezone)
  const completed = task.subtasks.filter((subtask) => subtask.checked).length
  const recurrenceLabel = recurrenceAccessibleName(task)
  const taskType = task.task_type ? formatTaskTypePathParts(task.task_type.name) : null
  const progressLabel = task.subtasks.length === 0
    ? `Add a subtask to ${task.title}`
    : `${completed} of ${task.subtasks.length} subtasks completed for ${task.title}`

  const readyButton = !isCompleted ? (
    <button
      type="button"
      aria-label={`${task.ready_to_plan ? 'Remove' : 'Add'} ${task.title} ${task.ready_to_plan ? 'from' : 'to'} Ready to Plan`}
      aria-pressed={task.ready_to_plan}
      aria-busy={readinessPending || undefined}
      title={task.ready_to_plan ? 'Remove from Ready to Plan' : 'Add to Ready to Plan'}
      className={`${iconAction} ${task.ready_to_plan ? 'bg-accent-tint text-accent dark:bg-accent-dark-tint dark:text-accent-dark' : ''}`}
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => {
        event.stopPropagation()
        void onToggleReady(task.id, !task.ready_to_plan)
      }}
    >
      <span className="material-symbols-outlined text-[16px]" aria-hidden>{task.ready_to_plan ? 'event_available' : 'event_upcoming'}</span>
    </button>
  ) : null

  const metadata = (
    <div className={`flex min-w-0 flex-wrap items-center text-xs text-on-surface-variant ${list ? 'gap-x-1.5' : 'gap-x-2'}`}>
      {planned ? <PlannedDateRow summary={planned} /> : null}
      {due ? <DeadlineBadge badge={due} /> : null}
      {task.subtasks.length > 0 || !isCompleted ? (
        <button
          type="button"
          title={progressLabel}
          aria-label={progressLabel}
          aria-expanded={subtasksOpen}
          aria-controls={subtasksOpen ? `task-${task.id}-subtasks` : undefined}
          className="inline-flex min-h-6 shrink-0 items-center gap-0.5 rounded px-0.5 text-[11px] tabular-nums hover:bg-surface-container focus-visible:outline-2 focus-visible:outline-accent"
          onPointerDown={(event) => event.stopPropagation()}
          onClick={(event) => {
            event.stopPropagation()
            setSubtasksOpen((current) => !current)
          }}
        >
          <span className="material-symbols-outlined text-[14px]" aria-hidden>account_tree</span>
          {task.subtasks.length > 0 ? `${completed}/${task.subtasks.length}` : null}
        </button>
      ) : null}
      {task.urgency || task.importance ? (
        <span className={`shrink-0 whitespace-nowrap ${list ? 'hidden sm:inline' : ''}`}>
          {task.urgency ? <span role="img" title={`Urgency: ${task.urgency}`} aria-label={`Urgency: ${task.urgency}`}>U{priorityArrows[task.urgency]}</span> : null}
          {task.urgency && task.importance ? ' ' : null}
          {task.importance ? <span role="img" title={`Importance: ${task.importance}`} aria-label={`Importance: ${task.importance}`}>I{priorityArrows[task.importance]}</span> : null}
        </span>
      ) : null}
    </div>
  )

  return (
    <article
      ref={attach}
      data-task-id={task.id}
      data-dragging={isDragging ? 'true' : undefined}
      tabIndex={0}
      aria-label={cardLabel(task)}
      onClick={() => onOpen()}
      onKeyDown={(event) => {
        if (event.currentTarget !== event.target || event.key !== 'Enter') return
        event.preventDefault()
        onOpen()
      }}
      className={[
        `group min-w-0 transition-opacity focus-visible:outline-2 focus-visible:outline-accent ${isCompleted ? 'cursor-pointer' : 'cursor-grab active:cursor-grabbing'}`,
        list ? 'px-2 py-0.5 hover:bg-surface-container-low' : 'rounded-xl border border-outline-variant/60 bg-surface-container-lowest px-2.5 pt-2 pb-1.5 hover:border-outline',
        isDragging ? 'opacity-45' : 'opacity-100',
      ].join(' ')}
    >
      <div className={`grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-1.5 ${list ? 'min-h-9 items-center' : 'items-start'}`}>
        <button
          type="button"
          aria-label={isCompleted ? 'Reopen Task' : 'Complete Task'}
          title={isCompleted ? 'Reopen Task' : 'Complete Task'}
          disabled={changingCompletion}
          className={`${iconAction} group/check cursor-pointer disabled:opacity-50 ${list ? 'max-sm:size-9' : ''}`}
          onPointerDown={(event) => event.stopPropagation()}
          onClick={async (event) => {
            event.stopPropagation()
            if (changingCompletion) return
            setChangingCompletion(true)
            try {
              await onSetTaskCompletion(task.id, !isCompleted)
            } catch {
              // The page displays the request error.
            } finally {
              setChangingCompletion(false)
            }
          }}
        >
          <span className={`inline-grid size-[18px] place-items-center rounded-full border ${isCompleted ? 'border-done bg-done text-on-done dark:border-done-dark dark:bg-done-dark dark:text-on-done-dark' : 'border-outline group-hover/check:border-accent group-hover/check:text-accent dark:group-hover/check:border-accent-dark dark:group-hover/check:text-accent-dark'}`}>
            <span className={`material-symbols-outlined text-[13px] ${isCompleted ? '' : 'invisible group-hover/check:visible group-focus-visible/check:visible'}`} aria-hidden>check</span>
          </span>
        </button>
        <div className={`min-w-0 ${list ? 'min-[720px]:flex min-[720px]:items-center min-[720px]:gap-3' : 'pt-1'}`}>
          <h3 title={task.title} className={`text-sm font-medium leading-[1.3] text-on-surface ${list ? 'truncate min-[720px]:min-w-0 min-[720px]:flex-1' : 'line-clamp-2 wrap-anywhere'} ${isCompleted ? 'text-on-surface-variant line-through' : ''}`}>
            {task.title}
          </h3>
          <div className={`flex min-w-0 items-center gap-x-2 ${list ? 'max-[480px]:flex-col max-[480px]:items-start min-[720px]:w-[55%]' : 'mt-1'}`}>
            <span className={`flex min-w-0 max-w-full items-center gap-1 text-[11px] leading-4 text-on-surface-variant ${list ? 'min-[480px]:flex-1' : ''}`}>
              <span className="truncate" title={task.project?.name ?? 'Admin'}>{task.project?.name ?? 'Admin'}</span>
              {taskType ? <><span aria-hidden>·</span><span className="truncate" title={taskType.fullLabel}>{taskType.leafLabel}</span></> : null}
              {recurrenceLabel ? (
                <span role="img" aria-label={recurrenceLabel} className="inline-flex shrink-0 items-center gap-0.5" title={recurrenceLabel}>
                  <span className="material-symbols-outlined text-[13px]" aria-hidden>repeat</span>
                  <span aria-hidden className={list ? 'hidden lg:inline' : 'max-md:hidden'}>Recurring</span>
                </span>
              ) : null}
            </span>
            {list ? metadata : null}
          </div>
          {(task.outstanding_occurrence_count ?? 1) > 1 || (task.recurrence_kind === 'quota_parent' && task.quota_period_start && task.quota_period_end) ? (
            <div className="mt-0.5 flex flex-wrap gap-x-2 text-[11px] text-on-surface-variant tabular-nums">
              {(task.outstanding_occurrence_count ?? 1) > 1 ? <span>{task.outstanding_occurrence_count} outstanding</span> : null}
              {task.recurrence_kind === 'quota_parent' && task.quota_period_start && task.quota_period_end ? (
                <span>{formatQuotaPeriod(task.quota_period_start, task.quota_period_end)} · {task.quota_completed ?? 0}/{task.expected_sessions ?? 0}</span>
              ) : null}
            </div>
          ) : null}
        </div>
        <div className="flex items-center">
          {list ? readyButton : null}
          {!isCompleted ? (
            <details className="relative" onPointerDown={(event) => event.stopPropagation()} onClick={(event) => event.stopPropagation()}>
              <summary aria-label={`Actions for ${task.title}`} className={`${iconAction} cursor-pointer list-none`}>
                <span className="material-symbols-outlined text-[17px]" aria-hidden>more_horiz</span>
              </summary>
              <div className="absolute right-0 z-40 w-44 rounded-lg border border-outline-variant/60 bg-surface-container-lowest p-1 shadow-lg">
                <button type="button" className="w-full rounded-md p-2 text-left text-sm hover:bg-surface-container-low" onClick={(event) => {
                  event.currentTarget.closest('details')?.removeAttribute('open')
                  onMoveProject(task)
                }}>Move to project</button>
              </div>
            </details>
          ) : null}
        </div>
      </div>
      {!list && (!isCompleted || planned || due || task.subtasks.length || task.urgency || task.importance) ? (
        <div className="mt-0.5 flex min-h-7 items-center justify-between gap-1 pl-1">
          {metadata}
          {readyButton}
        </div>
      ) : null}
      {readinessPending ? <span role="status" aria-label={`${task.title} readiness`} className="sr-only">Saving Ready to Plan…</span> : null}
      <ReadinessFailureNotice task={task} className="mt-2" />

      {subtasksOpen ? (
        <section
          id={`task-${task.id}-subtasks`}
          aria-label={`Subtasks for ${task.title}`}
          className="mt-3 border-t border-outline-variant/15 pt-3 dark:border-dark-outline-variant/30"
          onPointerDown={(event) => event.stopPropagation()}
          onClick={(event) => event.stopPropagation()}
        >
          {task.subtasks.length > 0 ? (
            <div className="space-y-1.5">
              {task.subtasks.map((subtask) => {
                const isCompleted = subtask.checked
                return (
                  <div key={subtask.id} className="rounded-xl bg-surface-container-low/70 p-2 dark:bg-dark-surface-container/70">
                    <div className="flex items-start gap-2">
                      <input
                        type="checkbox"
                        className="mt-0.5 shrink-0"
                        checked={isCompleted}
                        disabled={task.status === 'completed' || busySubtaskId === subtask.id}
                        aria-label={`${isCompleted ? 'Uncheck' : 'Check'} subtask ${subtask.title}`}
                        onChange={async () => {
                          setBusySubtaskId(subtask.id)
                          try {
                            await onSetSubtaskChecked(subtask.id, !isCompleted)
                          } catch {
                            // The page presents the request error and the server state remains authoritative.
                          } finally {
                            setBusySubtaskId(null)
                          }
                        }}
                      />
                      <SubtaskTitle id={subtask.id} title={subtask.title} disabled={task.status === 'completed'} onRename={onRenameSubtask} className={`min-w-0 flex-1 text-left text-sm leading-snug ${isCompleted ? 'text-on-surface-variant line-through' : ''}`} />
                    </div>
                  </div>
                )
              })}
            </div>
          ) : (
            <p className="text-xs text-on-surface-variant">No subtasks yet.</p>
          )}
          {task.status !== 'completed' ? <form
            className="mt-2 flex gap-1.5"
            onSubmit={async (event) => {
              event.preventDefault()
              const cleanTitle = subtaskTitle.trim()
              if (!cleanTitle || addingSubtask) return
              setAddingSubtask(true)
              try {
                await onAddSubtask(task.id, cleanTitle)
                setSubtaskTitle('')
              } catch {
                // Keep the subtask title available for retry.
              } finally {
                setAddingSubtask(false)
              }
            }}
          >
            <input
              aria-label={`New subtask for ${task.title}`}
              placeholder="Add a subtask"
              value={subtaskTitle}
              onChange={(event) => setSubtaskTitle(event.target.value)}
              className="min-w-0 flex-1 rounded-lg bg-surface-container-low px-2 py-1.5 text-xs outline-none focus-visible:ring-1 focus-visible:ring-primary/25 dark:bg-dark-surface-container"
            />
            <button type="submit" aria-label={`Add subtask to ${task.title}`} disabled={addingSubtask || !subtaskTitle.trim()} className="rounded-lg bg-primary px-2 py-1.5 text-xs text-on-primary disabled:opacity-40">
              Add
            </button>
          </form> : null}
        </section>
      ) : null}
    </article>
  )
}

function cardLabel(task: BattleTask) {
  const title = task.status === 'completed' ? task.title : `Move ${task.title}`
  return [title, recurrenceAccessibleName(task)].filter(Boolean).join('. ')
}

function recurrenceAccessibleName(task: BattleTask) {
  if (!task.recurring_template_id || task.parent_id !== null) return null
  const seriesTitle = task.recurring_template_title?.trim()
  if (task.recurrence_kind === 'quota_parent') {
    return seriesTitle
      ? `Quota Tracker from Recurring Task Series ${seriesTitle}`
      : 'Quota Tracker from a Recurring Task Series'
  }
  return seriesTitle
    ? `Recurring Task Occurrence from ${seriesTitle}`
    : 'Recurring Task Occurrence'
}

function PlannedDateRow({ summary }: { summary: PlannedDateSummaryValue }) {
  const fullLabel = `Planned ${summary.relativeLabel ? `${summary.relativeLabel} · ` : ''}${summary.dateLabel}${summary.additionalCount ? ` +${summary.additionalCount}` : ''}`
  return (
    <span role="img" aria-label={fullLabel} title={fullLabel} className={`inline-flex min-w-0 items-center gap-0.5 whitespace-nowrap ${summary.tone === 'past' ? 'text-on-surface-variant' : 'font-medium text-planned'}`}>
      <span className="material-symbols-outlined text-[13px]" aria-hidden>event</span>
      <span aria-hidden className="truncate">{summary.relativeLabel ?? summary.dateLabel}{summary.additionalCount ? ` +${summary.additionalCount}` : ''}</span>
    </span>
  )
}

function formatQuotaPeriod(start: string, end: string) {
  const formatter = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' })
  const left = formatter.format(new Date(`${start}T12:00:00Z`))
  const right = formatter.format(new Date(`${end}T12:00:00Z`))
  return start === end ? left : `${left}–${right}`
}

function DeadlineBadge({ badge }: { badge: DeadlineBadgeValue }) {
  const toneClass = badge.tone === 'overdue'
    ? 'font-semibold text-error dark:text-red-300'
    : badge.tone === 'today' ? 'font-semibold text-on-surface' : 'text-on-surface-variant'
  return (
    <span role="img" aria-label={`Deadline: ${badge.label}`} title={`Deadline: ${badge.label}`} className={`inline-flex min-w-0 max-w-full items-center gap-0.5 whitespace-nowrap ${toneClass}`}>
      <span className="material-symbols-outlined text-[13px]" aria-hidden>flag</span>
      <span className="truncate">{badge.label}</span>
    </span>
  )
}
