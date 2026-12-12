import { fetchJson } from '../../lib/api/client'
import type { RecurrenceFrequency, RecurrenceMode, RecurrenceStatus } from '../../lib/api/types'

export type HabitDay = {
  date: string
  state: 'not_due' | 'excused' | 'upcoming' | 'open' | 'met' | 'missed' | 'partial' | 'count' | 'empty'
  count: number
  target: number | null
  tickable: boolean
}

export type HabitTotal = {
  done: number
  target: number
  unit: 'days' | 'sessions' | 'month'
  month: string | null
  tone: 'met' | 'missed' | 'open'
}

export type HabitItem = {
  item_id: number
  title: string
  days: HabitDay[]
  total: HabitTotal
}

export type Habit = {
  template_id: number
  title: string
  mode: RecurrenceMode
  status: RecurrenceStatus
  frequency: RecurrenceFrequency
  interval: number
  weekdays: number[]
  month_day: number | null
  quota_count: number | null
  days: HabitDay[]
  total: HabitTotal
  tracked: boolean
  items: HabitItem[]
}

export type HabitsWeek = {
  today: string
  week_start: string
  earliest_week_start: string
  habits: Habit[]
}

export type HabitTarget = {
  templateId: number
  itemId?: number
  date: string
}

export const habitsApi = {
  week: (date?: string) => fetchJson<HabitsWeek>(date ? `/habits?week=${encodeURIComponent(date)}` : '/habits'),
  record: ({ templateId, itemId, date }: HabitTarget, done: boolean) => {
    const item = itemId === undefined ? '' : `/items/${itemId}`
    return fetchJson<HabitsWeek>(`/habits/${templateId}${item}/days/${encodeURIComponent(date)}`, {
      method: done ? 'POST' : 'DELETE',
    })
  },
}
