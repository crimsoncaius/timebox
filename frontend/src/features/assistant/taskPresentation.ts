import { creationOnly, type TaskOperationResult, type TaskProposal, type TaskReviewTarget, type TaskTargetKind } from './taskProposals'

/** Literal Task Proposal presentation shared with Android's wording. */
export function taskFieldLabel(field: string) {
  return ({ ready_to_plan: 'Ready to Plan', task_type_id: 'Task Type', project_id: 'Project', reminder_at: 'Reminder', completed_at: 'Completed', completion: 'Completion', quota_tracker_status: 'Quota Tracker status' } as Record<string, string>)[field]
    ?? field.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase())
}
export const formatInstant = (value: string, zone: string) => `${new Intl.DateTimeFormat(undefined, { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))} · ${zone}`

/** Literal values; date precision never exposes the storage-only noon instant. */
export function taskDisplayValue(value: unknown, field: string, zone: string, references: TaskProposal['references'] = {}): string {
  if (field === 'description') return 'Description changed · separate review'
  if (value == null) return 'None'
  if (field === 'status' || field === 'quota_tracker_status') {
    if (value === 'in_progress') return 'Active'
    if (value === 'open') return 'To Do'
    if (value === 'completed') return 'Done'
  }
  if (field === 'project_id' || field === 'task_type_id') {
    const ref = references[`${field}:${value}`]
    return ref ? `${field === 'project_id' ? ref.name : ref.path} (#${value})` : `#${value}`
  }
  if ((field === 'reminder_at' || field === 'completed_at') && typeof value === 'string') return formatInstant(value, zone)
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (Array.isArray(value)) return value.map(v => taskDisplayValue(v, '', zone)).join('\n') || 'None'
  if (typeof value === 'object') {
    const v = value as Record<string, unknown>
    if (field === 'deadline') return v.kind === 'date' ? String(v.date) : v.instant ? formatInstant(String(v.instant), zone) : 'None'
    if (field === 'reminder_at' && v.instant) return formatInstant(String(v.instant), zone)
    if (v.precision === 'date') return `${v.local_date} · ${v.reporting_timezone}`
    if (v.precision === 'instant' && v.instant) return formatInstant(String(v.instant), zone)
    return Object.entries(v).map(([k, item]) => `${taskFieldLabel(k)}: ${taskDisplayValue(item, k, zone, references)}`).join('\n')
  }
  return String(value)
}

export const taskKindLabel: Record<TaskTargetKind, string> = {
  ordinary: 'Task', subtask: 'Subtask', occurrence: 'Task Occurrence', session: 'Session Task', series: 'Recurring Task Series',
}

const taskActions: Record<string, string> = {
  complete_now: 'Complete task',
  complete_at: 'Record earlier completion',
  reopen_task: 'Reopen task',
  trash_task: 'Move task to Trash',
  delete_task: 'Delete task permanently',
  restore_task: 'Restore task from Trash',
  archive_task: 'Archive task',
  unarchive_task: 'Unarchive task',
  set_task_position: 'Reorder task',
  remove_subtask: 'Move Subtask to Trash',
  pause_series: 'Pause Recurring Task Series',
  end_series: 'End Recurring Task Series',
  patch_series: 'Update Recurring Task Series',
}

export function taskReviewAction(target: TaskReviewTarget) {
  if (target.before == null) return target.kind === 'subtask' ? 'Create Subtask' : 'Create task'
  const actions = target.transitions.flatMap(transition => {
    if (transition === 'move_subtask') return [target.before?.parent_id === target.after.parent_id ? 'Reorder Subtask' : 'Move Subtask']
    return taskActions[transition] ? [taskActions[transition]] : []
  })
  if (actions.length) return actions.join(' / ')
  if ('position' in target.after && target.kind === 'ordinary') return 'Reorder task'
  return target.kind === 'subtask' ? 'Update Subtask' : 'Update task'
}
export function taskConfirmationLabel(p: TaskProposal) {
  const targets = p.review_targets
  if (targets.length > 5) return `Apply all ${targets.length} changes`
  if (creationOnly(p)) { const count = targets.filter(t => t.kind === 'ordinary').length; return count === 1 ? 'Create task' : `Create ${count} tasks` }
  if (targets.length > 1) return targets.every(t => t.kind === 'ordinary') ? targets.length === 2 ? 'Confirm both tasks' : `Confirm all ${targets.length} tasks` : 'Confirm all changes'
  const target = targets[0]
  if (target.before == null) return 'Confirm creation'
  if (target.transitions.length > 1) return 'Confirm changes'
  if (target.transitions.some(t => t === 'complete_now' || t === 'complete_at')) return 'Confirm completion'
  if (target.transitions.includes('reopen_task')) return 'Confirm reopening'
  if (target.transitions.some(t => ['trash_task', 'delete_task', 'restore_task', 'archive_task', 'unarchive_task', 'remove_subtask', 'pause_series', 'end_series'].includes(t))) return taskReviewAction(target)
  return 'Confirm changes'
}
export function isGenericUndo(result: {
  receipt?: { target_ids?: number[]; undo?: { limitations?: string }; changes?: { approved_after_values: Record<string, unknown> }[] } | null
  undo_result?: { receipt?: { target_ids?: number[] } | null } | null
}) {
  const { receipt, undo_result } = result
  if (receipt?.target_ids || undo_result?.receipt?.target_ids) return true
  if (!receipt?.undo?.limitations) return false
  const values = receipt.changes?.[0]?.approved_after_values
  return receipt.changes?.length !== 1 || !(values?.status === 'completed' || 'completion' in (values ?? {}))
    || !receipt.undo.limitations.includes('Tracking stays stopped')
}

export function taskStatusLabel(status: string, result?: TaskOperationResult | null) {
  const state = result?.submission?.state
  if (state === 'not_seen') return 'Outcome unknown. The request may still arrive; check the result.'
  if (state === 'rolled_back') return 'Rolled back. No changes from this submission were saved.'
  if (state === 'rejected') return 'Submission rejected. No changes from this submission were saved.'
  return ({
    draft: 'Waiting for the response to finish and be saved.', pending: 'Pending review. No task changes applied.',
    suspended: 'Creation paused while you revise. Retry or keep the previous proposal.', applied: 'Saved result available below.',
    stale: 'The reviewed state changed. Refresh and review again.', cancelled: 'Proposal dismissed.', replaced: 'Replaced by a newer review.',
    expired: 'Review expired. Refresh before confirming.', invalid: 'This response did not finish successfully. Confirmation unavailable.',
  } as Record<string, string>)[status] ?? 'Outcome unknown. Check result before making overlapping changes.'
}
