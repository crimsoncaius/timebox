import { creationOnly, type TaskOperationResult, type TaskProposal, type TaskReviewTarget } from './taskProposals'

/** Literal Task Proposal presentation shared with Android's wording. */
export function taskFieldLabel(field: string) {
  return ({ ready_to_plan: 'Ready to Plan', task_type_id: 'Task Type', project_id: 'Project', reminder_at: 'Reminder', completed_at: 'Completed', completion: 'Completion' } as Record<string, string>)[field]
    ?? field.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase())
}
export const formatInstant = (value: string, zone: string) => `${new Intl.DateTimeFormat(undefined, { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))} · ${zone}`

/** Literal values; date precision never exposes the storage-only noon instant. */
export function taskDisplayValue(value: unknown, field: string, zone: string, references: TaskProposal['references'] = {}): string {
  if (field === 'description') return 'Description changed · separate review'
  if (value == null) return 'None'
  if (field === 'project_id' || field === 'task_type_id') {
    const ref = references[`${field}:${value}`]
    return ref ? `${field === 'project_id' ? ref.name : ref.path} (#${value})` : `#${value}`
  }
  if ((field === 'reminder_at' || field === 'completed_at') && typeof value === 'string') return formatInstant(value, zone)
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (Array.isArray(value)) return value.map(v => taskDisplayValue(v, '', zone)).join('\n') || 'None'
  if (typeof value === 'object') {
    const v = value as Record<string, unknown>
    if (field === 'deadline' || v.kind) return v.kind === 'date' ? String(v.date) : v.instant ? formatInstant(String(v.instant), zone) : 'None'
    if (field === 'reminder_at' && v.instant) return formatInstant(String(v.instant), zone)
    if (v.precision === 'date') return `${v.local_date} · ${v.reporting_timezone}`
    if (v.precision === 'instant' && v.instant) return formatInstant(String(v.instant), zone)
    return Object.entries(v).map(([k, item]) => `${taskFieldLabel(k)}: ${taskDisplayValue(item, k, zone, references)}`).join('\n')
  }
  return String(value)
}

export function taskReviewAction(target: TaskReviewTarget) {
  if (target.before == null) return target.kind === 'subtask' ? 'Create Subtask' : 'Create task'
  if (target.transitions.includes('complete_now')) return 'Complete task'
  if (target.transitions.includes('complete_at')) return 'Record earlier completion'
  if (target.transitions.includes('reopen_task')) return 'Reopen task'
  return target.kind === 'subtask' ? 'Update Subtask' : 'Update task'
}
export function taskConfirmationLabel(p: TaskProposal) {
  const targets = p.review_targets
  if (creationOnly(p)) { const count = targets.filter(t => t.kind === 'ordinary').length; return count === 1 ? 'Create task' : `Create ${count} tasks` }
  if (targets.length > 1) return targets.every(t => t.kind === 'ordinary') ? targets.length === 2 ? 'Confirm both tasks' : `Confirm all ${targets.length} tasks` : 'Confirm all changes'
  const target = targets[0]
  if (target.before == null) return 'Confirm creation'
  if (target.transitions.some(t => t === 'complete_now' || t === 'complete_at')) return 'Confirm completion'
  if (target.transitions.includes('reopen_task')) return 'Confirm reopening'
  return 'Confirm changes'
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
