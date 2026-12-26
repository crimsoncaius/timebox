import { useMemo, useSyncExternalStore } from 'react'
import { plannerKey } from '../../lib/plannerSession'

export type DailyReminderKind = 'planning' | 'review'
export type DailyReminderSetting = { enabled: boolean; time: string }
export type LocalReminderSettings = Record<DailyReminderKind, DailyReminderSetting> & {
  plannedBlocks: { enabled: boolean; leadMinutes: number }
}

export const DAILY_REMINDERS = {
  planning: { label: 'Day planning reminder', title: 'Plan your day' },
  review: { label: 'Day review reminder', title: 'Review your day' },
}
export const DAILY_REMINDER_KINDS = Object.keys(DAILY_REMINDERS) as DailyReminderKind[]
export const PLANNED_BLOCK_LEADS = [0, 1, 5, 10, 15, 30]
const DEFAULT_SETTINGS: LocalReminderSettings = {
  planning: { enabled: false, time: '09:00' },
  review: { enabled: false, time: '18:00' },
  plannedBlocks: { enabled: false, leadMinutes: 5 },
}
const settingsKey = plannerKey(`timebox.reminders.v1:${import.meta.env.VITE_API_BASE_URL ?? '/api'}`)
const settingsChanged = 'timebox:local-reminders'

function readRawSettings() {
  try { return localStorage.getItem(settingsKey) } catch { return null }
}

function parseSettings(raw: string | null): LocalReminderSettings {
  if (!raw) return DEFAULT_SETTINGS
  try {
    const stored = JSON.parse(raw) as Partial<LocalReminderSettings> | null
    const daily = (kind: DailyReminderKind) => {
      const time = stored?.[kind]?.time
      return {
        enabled: stored?.[kind]?.enabled === true,
        time: typeof time === 'string' && /^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/.test(time)
          ? time : DEFAULT_SETTINGS[kind].time,
      }
    }
    const blockLead = stored?.plannedBlocks?.leadMinutes ?? DEFAULT_SETTINGS.plannedBlocks.leadMinutes
    return {
      planning: daily('planning'),
      review: daily('review'),
      plannedBlocks: {
        enabled: stored?.plannedBlocks?.enabled === true,
        leadMinutes: PLANNED_BLOCK_LEADS.includes(blockLead) ? blockLead : DEFAULT_SETTINGS.plannedBlocks.leadMinutes,
      },
    }
  } catch { return DEFAULT_SETTINGS }
}

export function legacySchedules() {
  const raw=readRawSettings()
  if(!raw) return {}
  const {planning,review,plannedBlocks}=parseSettings(raw)
  return {legacy:{planning:planning.enabled, planning_time:planning.time, daily_review:review.enabled,
    daily_review_time:review.time, block:plannedBlocks.enabled, lead:plannedBlocks.leadMinutes}}
}

function subscribeSettings(listener: () => void) {
  const onStorage = (event: StorageEvent) => { if (event.key === settingsKey || event.key === null) listener() }
  window.addEventListener('storage', onStorage)
  window.addEventListener(settingsChanged, listener)
  return () => {
    window.removeEventListener('storage', onStorage)
    window.removeEventListener(settingsChanged, listener)
  }
}

export function useLocalReminderSettings() {
  const raw = useSyncExternalStore(subscribeSettings, readRawSettings)
  return useMemo(() => parseSettings(raw), [raw])
}

export function updateLocalReminderSetting<K extends keyof LocalReminderSettings>(kind: K, change: Partial<LocalReminderSettings[K]>) {
  const settings = parseSettings(readRawSettings())
  localStorage.setItem(settingsKey, JSON.stringify({ ...settings, [kind]: { ...settings[kind], ...change } }))
  window.dispatchEvent(new Event(settingsChanged))
}

export const localReminderReceiptKey = `${settingsKey}:delivered`
