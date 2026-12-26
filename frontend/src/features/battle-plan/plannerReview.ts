import type { Action, Snapshot } from './plannerActions'

const kinds: Partial<Record<Action['kind'], string>> = {
  complete: 'Complete Task',
  reopen: 'Reopen Task',
  undo: 'Undo completion',
  check: 'Check Subtask',
  trash: 'Move to Trash',
  undo_trash: 'Restore from Trash',
}
const status = (value: unknown) => value === 'completed' ? 'Done' : value === 'in_progress' ? 'Active' : 'To Do'
const checked = (value: unknown) => value ? 'Checked' : 'Unchecked'

/** What a rejected Task change asked for and how the Task is now. Android and iPhone use the same wording. */
export function reviewChange(edit: { action?: Action; local: number; title: string }, view: Snapshot | undefined,
  ids: Record<number, number>) {
  const action = edit.action
  const label = action && kinds[action.kind]
  if (!action || !label) return
  const target = action.target ?? edit.local
  const id = ids[target] ?? target
  const task = view?.tasks.items.find(t => t.id === id)
  const child = view?.tasks.items.flatMap(t => t.subtasks).find(s => s.id === id)
  const before = action.expected?.status
  const from = before == null ? '' : status(before) + ' → '
  const saved = action.kind === 'complete' ? from + 'Done'
    : action.kind === 'reopen' ? from + 'To Do'
    : action.kind === 'undo' ? 'Done → ' + status(action.values.previous)
    : action.kind === 'check' ? checked(action.values.checked)
    : action.kind === 'trash' ? 'In Trash' : 'In Tasks'
  const reason = task?.is_blocked ? ' · Blocked' + (task.blocking_reason ? ': ' + task.blocking_reason : '') : ''
  return {
    title: task?.title ?? child?.title ?? edit.title,
    action: action.kind === 'check' && !action.values.checked ? 'Uncheck Subtask' : label,
    saved,
    current: task ? status(task.status) + reason : child ? checked(child.checked) : 'No longer in Tasks',
  }
}
