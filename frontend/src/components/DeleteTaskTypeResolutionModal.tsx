import { useEffect, useRef, useState } from 'react'
import type { TaskType, TaskTypeDeletePreview } from '../lib/api'

export function DeleteTaskTypeResolutionModal({
  preview,
  changed,
  migrateTargets,
  busy,
  onClose,
  onCascade,
  onMigrate,
}: {
  preview: TaskTypeDeletePreview
  changed: boolean
  migrateTargets: TaskType[]
  busy: boolean
  onClose: () => void
  onCascade: () => void
  onMigrate: (targetId: number) => void
}) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const [migrateToId, setMigrateToId] = useState<number | null>(null)

  useEffect(() => {
    if (!dialogRef.current?.open) dialogRef.current?.showModal()
    heading.current?.focus()
  }, [])

  const { task_type: taskType, goal_summaries: goals } = preview
  const {
    name: taskTypeName,
    usage_count: blockUsageCount = 0,
    task_usage_count: taskUsageCount = 0,
    archived_task_usage_count: archivedTaskUsageCount = 0,
    trashed_task_usage_count: trashedTaskUsageCount = 0,
    recurring_template_usage_count: seriesUsageCount = 0,
    time_goal_usage_count: goalUsageCount = 0,
  } = taskType
  const hasBlocks = blockUsageCount > 0
  const hasGoals = goalUsageCount > 0
  const unused = !hasGoals && !hasBlocks && taskUsageCount === 0 && seriesUsageCount === 0
  const selectedMigrateToId = migrateTargets.some((target) => target.id === migrateToId)
    ? migrateToId
    : (hasGoals ? null : (migrateTargets[0]?.id ?? null))
  const canMigrate = selectedMigrateToId != null
  const activeTaskUsageCount = taskType.active_task_usage_count ?? taskUsageCount - archivedTaskUsageCount - trashedTaskUsageCount
  const migrateLabel = hasGoals
    ? (hasBlocks ? 'Move blocks, retarget goals and delete type' : 'Retarget goals and delete type')
    : 'Move blocks and delete type'

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="delete-task-type-resolve-title"
      className="m-auto max-h-[90dvh] max-w-lg overflow-y-auto rounded-2xl border border-outline-variant/20 bg-surface-container-lowest p-0 text-on-surface shadow-xl backdrop:bg-black/40 dark:border-dark-outline-variant dark:bg-dark-surface-container-lowest dark:text-dark-on-surface"
      onCancel={(e) => {
        e.preventDefault()
        if (!busy) onClose()
      }}
    >
      <div className="border-b border-outline-variant/15 px-5 py-4 dark:border-dark-outline-variant/25">
        <h2 ref={heading} tabIndex={-1} id="delete-task-type-resolve-title" className="font-headline text-lg font-light tracking-tight outline-none">
          Remove task type?
        </h2>
        {changed && <p role="alert" className="mt-2 text-sm text-error">
          The Task Type or its references changed. Nothing was deleted. Review the updated details before deleting.
        </p>}
        <p className="mt-2 wrap-anywhere font-body text-sm font-light leading-relaxed text-on-surface-variant dark:text-dark-on-surface-variant">
          <span className="text-on-surface dark:text-dark-on-surface">{taskTypeName}</span>
          {unused ? ' has no references' : ' is used by ' + [
            blockUsageCount > 0 && `${blockUsageCount} time block${blockUsageCount === 1 ? '' : 's'}`,
            taskUsageCount > 0 && `${activeTaskUsageCount} active task${activeTaskUsageCount === 1 ? '' : 's'}, ${archivedTaskUsageCount} archived task${archivedTaskUsageCount === 1 ? '' : 's'}, and ${trashedTaskUsageCount} trashed task${trashedTaskUsageCount === 1 ? '' : 's'}`,
            seriesUsageCount > 0 && `${seriesUsageCount} Recurring Task Series`,
            hasGoals && `${goalUsageCount} Time Goal${goalUsageCount === 1 ? '' : 's'}`,
          ].filter(Boolean).join(' and ')}.
          {' '}Choose how to proceed. This cannot be undone.
          {taskUsageCount > 0 && ' All affected tasks will become Unset. Restoring archived or trashed tasks will not restore their type.'}
          {hasBlocks && ' Blocks are classified independently of tasks. Only blocks using this type are affected.'}
          {hasGoals && ' The choice applies to active and ended goals.'}
        </p>
        {hasGoals && <ul aria-label="Affected Time Goals" className="mt-3 space-y-1 text-sm">
          {goals.map((goal, index) => <li key={index}>{goal}</li>)}
        </ul>}
      </div>
      <div className="flex flex-col gap-3 px-5 py-4">
        <button
          type="button"
          disabled={busy}
          className="rounded-xl border border-error/25 bg-error-container/20 px-4 py-3 text-left font-body text-sm font-light text-on-error-container transition-opacity hover:bg-error-container/30 disabled:opacity-50 dark:border-error/30 dark:bg-error-container/15 dark:text-dark-on-error-container"
          onClick={() => onCascade()}
        >
          <span className="font-headline text-sm font-normal text-error dark:text-error">
            {hasGoals
              ? (hasBlocks ? 'Delete type, time blocks and goals' : 'Delete type and goals')
              : (hasBlocks ? 'Delete type and all time blocks' : 'Remove task type')}
          </span>
          <span className="mt-1 block text-xs text-on-surface-variant dark:text-dark-on-surface-variant">
            {hasBlocks ? 'Permanently removes every Planned or Actual Block that uses this type. ' : ''}
            {hasGoals ? 'Permanently removes these goals, including their targets and results. ' : ''}
            {taskUsageCount > 0 ? 'Tasks remain, with their task type cleared. ' : ''}
            {seriesUsageCount > 0 ? 'Recurring Task Series remain, with their task type cleared.' : ''}
          </span>
        </button>

        {(hasBlocks || hasGoals) && <div
          className="rounded-xl border border-outline-variant/20 bg-surface-container-low/50 px-4 py-3 dark:border-dark-outline-variant dark:bg-dark-surface-container/40"
        >
          <span className="font-headline text-sm font-normal text-on-surface dark:text-dark-on-surface">
            Move references to another type
          </span>
          <p className="mt-1 font-body text-xs font-light text-on-surface-variant dark:text-dark-on-surface-variant">
            {hasBlocks && 'Time blocks move to the selected type. '}
            {hasGoals && 'Goals keep their targets and periods. Historical progress is recalculated using the new type. '}
            {taskUsageCount > 0 ? ' Tasks remain, with their task type cleared.' : ''}
            {seriesUsageCount > 0 ? ' Recurring Task Series remain, with their task type cleared.' : ''}
          </p>
          {migrateTargets.length > 0 ? (
            <label className="mt-3 block font-body text-xs font-medium text-on-surface-variant dark:text-dark-on-surface-variant">
              <span className="sr-only">Target task type</span>
              <select
                className="mt-1 w-full rounded-lg border-0 bg-surface-container-highest/90 px-3 py-2.5 font-body text-sm font-light text-on-surface outline-none ring-1 ring-outline-variant/20 focus-visible:ring-primary/25 dark:bg-dark-surface-container-high/80 dark:text-dark-on-surface dark:ring-dark-outline-variant/40"
                value={selectedMigrateToId ?? ''}
                disabled={busy}
                onChange={(ev) => setMigrateToId(Number(ev.target.value))}
              >
                <option value="" disabled>Choose a Task Type</option>
                {migrateTargets.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <p className="mt-3 font-body text-xs font-light text-on-surface-variant dark:text-dark-on-surface-variant">
              Add another Task Type to move these references.
            </p>
          )}
          <button
            type="button"
            disabled={busy || !canMigrate}
            className="mt-3 w-full rounded-lg bg-linear-to-br from-primary to-primary-dim px-4 py-2.5 font-headline text-sm font-light text-on-primary transition-opacity hover:opacity-95 disabled:cursor-not-allowed disabled:opacity-40 dark:from-primary/90 dark:to-primary-dim/90"
            onClick={() => {
              if (selectedMigrateToId != null) onMigrate(selectedMigrateToId)
            }}
          >
            {migrateLabel}
          </button>
        </div>}
      </div>
      <div className="flex justify-end gap-2 border-t border-outline-variant/15 px-5 py-3 dark:border-dark-outline-variant/25">
        <button
          type="button"
          disabled={busy}
          className="rounded-lg px-4 py-2 font-label text-xs uppercase tracking-wider text-on-surface-variant transition-colors hover:bg-surface-container-high disabled:opacity-50 dark:text-dark-on-surface-variant dark:hover:bg-dark-surface-container-high"
          onClick={onClose}
        >
          Cancel
        </button>
      </div>
    </dialog>
  )
}
