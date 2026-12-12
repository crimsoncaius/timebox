import type { Location } from 'react-router-dom'
import { calendarIsoDateInTimeZone } from '../../lib/time'
import { getActivityRepository } from '../activity/activityRepository'

type Row = { id: string; label: string }
export type AssistantScreen = {
  page: 'day' | 'assistant' | 'battle_plan' | 'recurring' | 'chronicle' | 'habits' | 'goals' | 'settings' | 'task_types'
  date?: string
  tasks?: Row[]
  habits?: Row[]
  selected_ids?: string[]
}

function isoDate(value: unknown): string | undefined {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return
  const parsed = new Date(`${value}T00:00:00Z`)
  if (Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value) return value
}

function visibleRows(attribute: string, labelSelector: string) {
  const rows = new Map<string, Row>()
  const selected = new Set<string>()
  for (const element of document.querySelectorAll<HTMLElement>(`main [${attribute}]`)) {
    if (element.closest('[hidden]') || element.checkVisibility?.({ visibilityProperty: true }) === false) continue
    const id = element.getAttribute(attribute)
    const label = element.querySelector(labelSelector)?.textContent?.trim()
    if (!id || id.length > 100 || !label) continue
    if (rows.size < 200 && !rows.has(id)) rows.set(id, { id, label: Array.from(label).slice(0, 500).join('') })
    if (rows.has(id) && element.querySelector('[aria-pressed="true"]')) selected.add(id)
  }
  return { rows: [...rows.values()], selected: [...selected] }
}

export function captureAssistantScreen({ pathname: path, search }: Pick<Location, 'pathname' | 'search'>): AssistantScreen | undefined {
  const pathname = path.replace(/\/$/, '') || '/'
  const params = new URLSearchParams(search)
  if (pathname === '/' || pathname.startsWith('/day/')) {
    const repository = getActivityRepository()
    const snapshot = repository.getSnapshot().snapshot
    const date = pathname === '/' && snapshot
      ? calendarIsoDateInTimeZone(new Date(repository.now()), snapshot.reporting_timezone)
      : isoDate(pathname.split('/')[2])
    const { rows, selected } = visibleRows('data-ready-task-id', 'button[aria-pressed] > span')
    return { page: 'day', date, tasks: rows, selected_ids: selected }
  }
  switch (pathname) {
    case '/assistant': return { page: 'assistant' }
    case '/settings': return { page: 'settings' }
    case '/task-types': return { page: 'task_types' }
    case '/time-goals': return { page: 'goals', date: isoDate(params.get('week')) }
    case '/history': return { page: 'chronicle', date: isoDate(params.get('view') === 'trends' ? params.get('end') : params.get('date')) }
    case '/battle-plan': {
      if (params.get('view') === 'recurring') return { page: 'recurring' }
      const { rows } = visibleRows('data-task-id', 'h3')
      const selected = params.get('task')
      return { page: 'battle_plan', tasks: rows, selected_ids: selected && rows.some(row => row.id === selected) ? [selected] : [] }
    }
    case '/habits': {
      const { rows } = visibleRows('data-habit-id', '[data-habit-label]')
      const week = document.querySelector('main table[aria-label="Weekly habits"]')
      const date = week?.querySelector('time[aria-current="date"]') ?? week?.querySelector('time')
      return { page: 'habits', date: isoDate(date?.getAttribute('datetime') ?? params.get('week')), habits: rows }
    }
  }
}

export function assistantNavigationPath(data: Record<string, unknown>): string | undefined {
  const date = isoDate(data.date)
  if (data.date != null && !date) return
  switch (data.page) {
    case 'day': return date ? `/day/${date}` : '/'
    case 'assistant': return '/assistant'
    case 'battle_plan': return '/battle-plan'
    case 'recurring': return '/battle-plan?view=recurring'
    case 'chronicle': return date ? `/history?date=${date}` : '/history'
    case 'habits': return date ? `/habits?week=${date}` : '/habits'
    case 'goals': return date ? `/time-goals?week=${date}` : '/time-goals'
    case 'settings': return '/settings'
  }
}
