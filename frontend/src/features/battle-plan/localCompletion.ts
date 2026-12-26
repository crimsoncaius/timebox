import type { BattleTask } from '../../lib/api/types'
import { retireCompletionUndo } from '../../components/useUndoNotice'
import { getActivityRepository } from '../activity/activityRepository'
import { completionUndo, expectedFields } from './plannerActions'
import { plannerSync } from './plannerSync'

export async function localCompletion(task: BattleTask, completed: boolean) {
  const sync = plannerSync
  if (!sync) throw Error('Planner sync is unavailable.')
  const activity = getActivityRepository().state
  if (activity.pending || activity.busy) throw Error('Finish syncing Activity Tracking before changing completion.')
  const current = activity.snapshot?.current
  const running = current?.task_id === task.id ? current : null
  const operation = await sync.action({
    kind: completed ? 'complete' : 'reopen',
    target: task.id,
    values: completed ? {
      captured_at: new Date().toISOString(),
      running_id: running?.id ?? null,
      keep_id: running?.planned_block_id ?? null,
    } : {},
    expected: { ...expectedFields(task, ['status', 'completed_at']), completion_generation: task.completion_generation },
  }, task.title)
  if (!completed) {
    // A notice offered before the first sync still holds the local ID.
    const local = Object.entries(sync.current()?.ids ?? {}).filter(([, id]) => id === task.id).map(([id]) => Number(id))
    retireCompletionUndo([task.id, ...local])
  }
  return async () => {
    await sync.action(completionUndo(task, operation), task.title)
  }
}
