import { plannerKey } from '../../lib/plannerSession'
import type { BattleTask, RecurringTemplate } from '../../lib/api'
export type BattlePlanScope = 'all' | 'admin' | `project:${number}`

export const BATTLE_PLAN_STORAGE_KEY = plannerKey('timebox:battle-plan:v1')

export function persistBattlePlanScope(scope: BattlePlanScope) {
  try {
    const stored = JSON.parse(localStorage.getItem(BATTLE_PLAN_STORAGE_KEY) ?? '{}') as Record<string, unknown>
    localStorage.setItem(BATTLE_PLAN_STORAGE_KEY, JSON.stringify({ ...stored, version: 1, scope }))
  } catch {
    localStorage.setItem(BATTLE_PLAN_STORAGE_KEY, JSON.stringify({ version: 1, scope }))
  }
}

/** Tasks and their Subtasks that a Project Deletion would remove. */
export function projectTaskCount(tasks: BattleTask[], projectId: number) {
  return tasks.reduce(
    (count, task) => count + (task.project_id === projectId ? 1 + task.subtasks.length : 0),
    0,
  )
}

/** Older servers let quotas store items. Keep them out of editors and Habit choices. */
export function scheduledChecklistItems(template: RecurringTemplate) {
  return template.mode === 'quota' ? [] : template.checklist_items
}
