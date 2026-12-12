import type { BattleTask, DayRead } from '../../lib/api'
import { fetchJson } from '../../lib/api/client'

export type PlanningPlacement = {
  date: string
  task: BattleTask
  start_minute: number
  end_minute: number
}

export type PlanningSession = {
  placements: PlanningPlacement[]
  saving: boolean
  error: string | null
}

export function plannedOccupancy(day: DayRead, placements: readonly PlanningPlacement[], exceptTaskId?: number) {
  return [
    ...day.time_blocks.filter(block => block.lane === 'planned'),
    ...placements.filter(placement => placement.date === day.date && placement.task.id !== exceptTaskId),
  ]
}

export function commitPlanningSession(placements: readonly PlanningPlacement[]) {
  return fetchJson<{ days: DayRead[] }>('/days/plan', {
    method: 'POST',
    body: JSON.stringify({ placements: placements.map(({ date, task, start_minute, end_minute }) => ({
      date, task_id: task.id, start_minute, end_minute,
    })) }),
  })
}
