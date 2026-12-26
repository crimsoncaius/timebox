import type { BattleTask, DayRead } from '../../lib/api'
import { moveObstacles } from '../../lib/blockPlacement'
import { plannerSync } from '../battle-plan/plannerSync'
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
    ...moveObstacles(day.time_blocks.filter((block) => block.lane === 'planned')),
    ...placements.filter((placement) => placement.date === day.date && placement.task.id !== exceptTaskId),
  ]
}

export async function commitPlanningSession(placements: readonly PlanningPlacement[]) {
  if (plannerSync && placements.length && placements.every((p) => plannerSync!.day(p.date))) {
    const dates = [...new Set(placements.map((p) => p.date))]
    await plannerSync.action(
      {
        kind: 'plan',
        timezone: plannerSync.day(dates[0])!.meta.timezone,
        values: {
          placements: placements.map(({ date, task, start_minute, end_minute }) => ({
            date,
            task_id: task.id,
            start_minute,
            end_minute,
          })),
        },
      },
      'Plan ' + dates.join(', '),
    )
    return { days: dates.map((d) => plannerSync!.day(d)!) }
  }
  return fetchJson<{ days: DayRead[] }>('/days/plan', {
    method: 'POST',
    body: JSON.stringify({
      placements: placements.map(({ date, task, start_minute, end_minute }) => ({
        date,
        task_id: task.id,
        start_minute,
        end_minute,
      })),
    }),
  })
}
