import { ContextualHelp } from '../../components/ContextualHelp'
import { READY_TASK_DRAG_TYPE } from '../../components/DayTimeline'
import { PointerSensor, useDraggable } from '@dnd-kit/react'
import { useReadinessCoordinator } from '../readiness/readinessCoordinator'
import { useId, useState } from 'react'
import type { BattleTask } from '../../lib/api'
import { formatTaskTypePathParts } from '../../lib/taskTypePaths'
import { ReadinessFailureNotice } from '../readiness/ReadinessFailureNotice'

export function ReadyToPlanDrawer({ tasks, selectedTaskId, dragInstance, busyTaskId, disabled = false, startCollapsed = false, onSelect }: {
  tasks: BattleTask[]
  selectedTaskId: number | null
  dragInstance: 'mobile' | 'desktop'
  busyTaskId: number | null
  disabled?: boolean
  startCollapsed?: boolean
  onSelect: (taskId: number | null) => void
}) {
  const [query, setQuery] = useState('')
  const [expanded, setExpanded] = useState(!startCollapsed)
  const listId = useId()
  const suggestions = tasks.filter(task => task.status === 'in_progress' || (task.recurrence_kind && task.ready_to_plan))
  const visible = query.trim()
    ? tasks.filter(task => task.title.toLowerCase().includes(query.trim().toLowerCase()))
    : suggestions
  const readiness = useReadinessCoordinator()

  return (
    <section data-ready-drawer className="border-t border-outline-variant/25 bg-surface-container-low px-3 dark:border-dark-surface-container dark:bg-[#151413]" aria-label="Ready to Plan tasks">
      <div className="flex items-center gap-2">
        <h2 className="min-w-0 flex-1">
          <button type="button" aria-expanded={expanded} aria-controls={listId}
            className="flex min-h-9 w-full items-center gap-2 text-left text-sm font-semibold"
            onClick={() => setExpanded(current => !current)}>
            Ready to Plan <span className="font-normal tabular-nums text-on-surface-variant">{suggestions.length}</span>
            <span aria-hidden className="material-symbols-outlined ml-auto text-base text-on-surface-variant">{expanded ? 'expand_less' : 'expand_more'}</span>
          </button>
        </h2>
        {expanded && <ContextualHelp title="Ready to Plan">Active tasks appear here automatically. Search to schedule a To Do task without changing its status.</ContextualHelp>}
      </div>
      <div id={listId} hidden={!expanded} className="pb-2">
          <input
            type="search"
            aria-label="Search all tasks"
            placeholder="Search all tasks"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="mb-2 w-full rounded-md border border-outline-variant/25 bg-surface px-2 py-1.5 text-sm focus:border-accent dark:border-dark-outline-variant dark:bg-dark-surface"
          />

        <div
          data-testid="ready-to-plan-list"
          className="max-h-[min(24dvh,13rem)] space-y-1.5 overflow-y-auto overscroll-contain p-0.5"
        >
          {visible.map((task) => {
            const pending = readiness.stateFor(task.id).pending
            return (
              <ReadyToPlanTaskCard
                key={task.id}
                task={task}
                selected={task.id === selectedTaskId}
                dragInstance={dragInstance}
                disabled={disabled || busyTaskId != null || pending}
                pending={pending}
                onSelect={() => onSelect(task.id === selectedTaskId ? null : task.id)}
              />
            )
          })}
          {visible.length === 0 ? (
            <p className="px-1 py-1.5 text-xs text-on-surface-variant">
              {!query.trim() ? 'No suggestions. Search for a To Do task.' : 'No matching tasks.'}
            </p>
          ) : null}
        </div>
      </div>
    </section>
  )
}

function ReadyToPlanTaskCard({ task, selected, dragInstance, disabled, pending, onSelect }: {
  task: BattleTask
  selected: boolean
  dragInstance: 'mobile' | 'desktop'
  disabled: boolean
  pending: boolean
  onSelect: () => void
}) {
  const displayTitle = task.recurrence_kind === 'quota_session' && task.parent_title
    ? `${task.parent_title} · ${task.title}`
    : task.title
  const taskType = task.task_type?.name
  const { ref, handleRef, isDragging } = useDraggable({
    id: `ready-task:${dragInstance}:${task.id}`,
    type: READY_TASK_DRAG_TYPE,
    data: { taskId: task.id },
    sensors: [PointerSensor],
    disabled,
  })

  return (
    <div
      ref={ref}
      data-ready-task-id={task.id}
      data-dragging={isDragging ? 'true' : undefined}
      className={`flex w-full items-stretch rounded-md border text-left ${selected ? 'border-planned bg-planned-surface dark:border-planned-dark dark:bg-accent-dark-tint' : 'border-outline-variant/25 bg-white hover:border-outline-variant dark:border-dark-outline-variant dark:bg-dark-background'} ${isDragging ? 'z-80 cursor-grabbing opacity-80' : ''}`}
    >
      <button
        type="button"
        aria-label={pending ? `${displayTitle} is saving and unavailable to plan` : displayTitle}
        aria-pressed={selected}
        disabled={disabled}
        onClick={onSelect}
        className="flex min-h-8 min-w-0 flex-1 items-center justify-between gap-2 px-2 text-left disabled:opacity-55"
      >
        <span className="truncate text-xs font-medium text-on-surface">{displayTitle}</span>
        <span title={taskType} className="max-w-[40%] shrink-0 truncate text-[11px] text-on-surface-variant">
          {pending ? 'Saving…' : taskType ? formatTaskTypePathParts(taskType).leafLabel : 'Unset'}
        </span>
      </button>
      <ReadinessFailureNotice task={task} className="self-center px-2" />
      <button
        ref={handleRef}
        type="button"
        disabled={disabled}
        aria-label={`Drag ${displayTitle} to Planned timeline`}
        className="flex w-8 shrink-0 touch-none cursor-grab items-center justify-center rounded-r-md text-on-surface-variant hover:bg-primary/8 hover:text-primary active:cursor-grabbing disabled:cursor-wait disabled:opacity-40 pointer-coarse:min-h-11 pointer-coarse:w-11"
      >
        <span className="material-symbols-outlined text-[20px]" aria-hidden>drag_indicator</span>
      </button>
    </div>
  )
}
