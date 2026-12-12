import type { TimeGoalUnit } from '../../lib/api'

const dateLabel = new Intl.DateTimeFormat(undefined, {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
})

export function formatGoalDate(iso: string) {
  return dateLabel.format(new Date(iso))
}

export function formatGoalRange(start: string, end: string) {
  return start === end ? formatGoalDate(start) : dateLabel.formatRange(new Date(start), new Date(end))
}

export function shiftGoalDate(iso: string, days: number) {
  const date = new Date(iso)
  date.setUTCDate(date.getUTCDate() + days)
  return date.toISOString().slice(0, 10)
}

export function defaultGoalStart(today: string, unit: TimeGoalUnit) {
  if (unit === 'month') return today.slice(0, 7) + '-01'
  if (unit === 'week') return shiftGoalDate(today, -((new Date(today).getUTCDay() + 6) % 7))
  return today
}

export function firstGoalPeriodEnd(start: string, unit: TimeGoalUnit, interval: number) {
  const end = new Date(defaultGoalStart(start, unit))
  if (unit === 'month') {
    end.setUTCMonth(end.getUTCMonth() + interval, 0)
  } else {
    end.setUTCDate(end.getUTCDate() + interval * (unit === 'week' ? 7 : 1) - 1)
  }
  return end.getUTCFullYear() < 9999 ? end.toISOString().slice(0, 10) : null
}
