import type { BattleTask, DayRead } from '../../lib/api'
import { moveObstacles } from '../../lib/blockPlacement'
import { plannerSync } from '../battle-plan/plannerSync'
import { ApiHttpError, fetchJson } from '../../lib/api/client'

export type PlanningPlacement = {
  date: string
  task: BattleTask
  start_minute: number
  end_minute: number
}

export type PlanningSession = {
  placements: PlanningPlacement[]
  saving: boolean
  unconfirmed?: boolean
  error: string | null
}

export function plannedOccupancy(day: DayRead, placements: readonly PlanningPlacement[], exceptTaskId?: number) {
  return [
    ...moveObstacles(day.time_blocks.filter((block) => block.lane === 'planned')),
    ...placements.filter((placement) => placement.date === day.date && placement.task.id !== exceptTaskId),
  ]
}

export class UnconfirmedPlan extends Error {}

// Read every affected date before offering another write. Checking just the
// visible Day could otherwise recreate a placement saved on another date.
async function checkSavedPlan(placements: readonly PlanningPlacement[]) {
  const dates = [...new Set(placements.map(p => p.date))]
  let days: DayRead[]
  try {
    days = await Promise.all(dates.map(date => fetchJson<DayRead>(`/days/${date}`)))
  } catch {
    throw new UnconfirmedPlan('The plan may have been saved. Reconnect and check the save before editing.')
  }
  const remaining = placements.filter(p => !days.some(day => day.date === p.date && day.time_blocks.some(
    block => block.lane === 'planned' && block.task_id === p.task.id &&
      block.start_minute === p.start_minute && block.end_minute === p.end_minute,
  )))
  return { days, remaining }
}

export async function commitPlanningSession(placements: readonly PlanningPlacement[], checkOnly = false):
  Promise<{ days: DayRead[]; remaining?: PlanningPlacement[] }> {
  if (checkOnly) return checkSavedPlan(placements)
  const values = {
    placements: placements.map(({ date, task, start_minute, end_minute }) => ({
      date, task_id: task.id, start_minute, end_minute,
    })),
  }
  if (plannerSync && placements.length && placements.every((p) => plannerSync!.day(p.date))) {
    const dates = [...new Set(placements.map((p) => p.date))]
    await plannerSync.action(
      {
        kind: 'plan',
        timezone: plannerSync.day(dates[0])!.meta.timezone,
        values,
      },
      'Plan ' + dates.join(', '),
    )
    return { days: dates.map((d) => plannerSync!.day(d)!) }
  }
  try {
    return await fetchJson<{ days: DayRead[] }>('/days/plan', {
      method: 'POST',
      body: JSON.stringify(values),
    })
  } catch (cause) {
    if (cause instanceof ApiHttpError && cause.status < 500 && cause.status !== 408) throw cause
    return checkSavedPlan(placements)
  }
}
