import type { ActualBlock } from '../../lib/api'
import type { ActivityCorrection, ActivityRepository } from './activityRepository'

export function isSameRunningActual(current: ActualBlock | null | undefined, actual: ActualBlock) {
  return current?.id === actual.id && current.start_at === actual.start_at && current.end_at === null &&
    current.updated_at === actual.updated_at && current.task_id === actual.task_id &&
    current.note === actual.note && current.name === actual.name && current.task_type_id === actual.task_type_id &&
    current.planned_block_id === actual.planned_block_id
}

export async function saveRunningActual(repository: ActivityRepository, actual: ActualBlock, patch: ActivityCorrection) {
  const saved = await repository.correct('edit', actual.id, patch, {
    allowRunningEdit: true,
    guard: ({ current }) => isSameRunningActual(current, actual) && !current?.task?.archived_at && !current?.task?.deleted_at,
  })
  if (!saved) throw new Error(repository.state.error ?? 'Could not save the Current Activity.')
}
