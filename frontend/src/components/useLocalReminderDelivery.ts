import { useEffect, useEffectEvent, useRef } from 'react'
import { getActivityRepository, matchesPlan, type ActivityPlan, type ActivitySnapshot } from '../features/activity/activityRepository'
import { DAILY_REMINDER_KINDS, DAILY_REMINDERS, localReminderReceiptKey, useLocalReminderSettings } from '../features/settings/localReminders'
import { blockPrimaryIdentity } from '../lib/blockIdentity'
import { calendarIsoDateInTimeZone } from '../lib/time'

export type ReminderPresentation = {
  title: string
  label: string
  detail?: string
  notificationTitle?: string
  href: string
  openLabel: string
}
type Presenter = (reminder: ReminderPresentation) => (() => void) | null

const minute = 60_000
const deliveryWindow = minute
const receiptLifetime = 2 * 24 * 60 * minute

function readReceipts(): Record<string, number> {
  try { return JSON.parse(localStorage.getItem(localReminderReceiptKey) ?? '{}') ?? {} } catch { return {} }
}

function alreadyTracks(current: ActivitySnapshot['current'], plan: ActivityPlan) {
  return current && (current.planned_block_id === plan.id || matchesPlan(current, plan))
}

export function browserNotificationsAllowed() {
  return typeof Notification !== 'undefined' && Notification.permission === 'granted'
}

export function useLocalReminderDelivery(present: Presenter) {
  const settings = useLocalReminderSettings()
  const enabled = settings.plannedBlocks.enabled || DAILY_REMINDER_KINDS.some(kind => settings[kind].enabled)
  const readSettings = useEffectEvent(() => settings)
  const show = useEffectEvent(present)
  const reconcile = useRef<(() => void) | null>(null)

  useEffect(() => {
    if (!enabled) return
    const repository = getActivityRepository()
    const handled = new Map<string, number>()
    const pending = new Set<string>()
    const visibleBlocks = new Map<string, () => void>()
    let knownBlocks = new Set<string>()
    let active = true

    const once = (key: string, handoff: () => boolean) => {
      if (handled.has(key) || pending.has(key)) return
      pending.add(key)
      const deliver = () => {
        pending.delete(key)
        if (!active) return
        const receipts = readReceipts()
        const now = Date.now()
        if (receipts[key] > now - receiptLifetime) {
          handled.set(key, receipts[key])
          return
        }
        if (!handoff()) return
        handled.set(key, now)
        const recent = Object.fromEntries(Object.entries(receipts).filter(([, at]) => at > now - receiptLifetime))
        try { localStorage.setItem(localReminderReceiptKey, JSON.stringify({ ...recent, [key]: now })) } catch { return }
      }
      if (navigator.locks) void navigator.locks.request(localReminderReceiptKey, deliver).catch(deliver)
      else void Promise.resolve().then(deliver)
    }

    const tick = () => {
      const settings = readSettings()
      const deviceNow = new Date()
      const deviceAt = deviceNow.getTime()
      for (const [key, at] of handled) {
        if (at <= deviceAt - receiptLifetime) handled.delete(key)
      }
      const { snapshot } = repository.getSnapshot()
      const planNow = repository.now()
      const timezone = snapshot?.reporting_timezone
      const canPresent = document.visibilityState === 'visible' || browserNotificationsAllowed()
      if (canPresent) {
        for (const kind of DAILY_REMINDER_KINDS) {
          const { enabled, time } = settings[kind]
          if (!enabled) continue
          const [hour, minutes] = time.split(':').map(Number)
          const fireAt = new Date(deviceNow).setHours(hour, minutes, 0, 0)
          if (deviceAt < fireAt || deviceAt >= fireAt + deliveryWindow) continue
          const day = `${deviceNow.getFullYear()}-${deviceNow.getMonth() + 1}-${deviceNow.getDate()}`
          once(`${kind}:${day}`, () => {
            const currentTime = Date.now()
            const latest = readSettings()[kind]
            if (!latest.enabled || latest.time !== time || currentTime < fireAt || currentTime >= fireAt + deliveryWindow) return false
            const zone = repository.getSnapshot().snapshot?.reporting_timezone
            return Boolean(show({
              label: DAILY_REMINDERS[kind].label,
              title: DAILY_REMINDERS[kind].title,
              href: zone ? `/day/${calendarIsoDateInTimeZone(new Date(repository.now()), zone)}` : '/',
              openLabel: 'Open Day',
            }))
          })
        }
      }

      const current = snapshot?.current
      const liveKeys = new Set<string>()
      const nextKnownBlocks = new Set<string>()
      if (settings.plannedBlocks.enabled && timezone) {
        for (const block of snapshot?.plans ?? []) {
          const start = Date.parse(block.start_at)
          const end = Date.parse(block.end_at)
          const key = `block:${block.id}@${start}`
          if (planNow >= end || (start < planNow && !knownBlocks.has(key))) continue
          nextKnownBlocks.add(key)
          const alreadyTracking = alreadyTracks(current ?? null, block)
          if (!alreadyTracking) liveKeys.add(key)
          const fireAt = start - settings.plannedBlocks.leadMinutes * minute
          if (planNow < fireAt || (!alreadyTracking && !canPresent)) continue
          once(key, () => {
            const latest = repository.getSnapshot().snapshot
            const now = repository.now()
            const plan = latest?.plans?.find(candidate => candidate.id === block.id && Date.parse(candidate.start_at) === start)
            const { enabled, leadMinutes } = readSettings().plannedBlocks
            if (!enabled || !latest || !plan || now < start - leadMinutes * minute || now >= Date.parse(plan.end_at)) return false
            if (alreadyTracks(latest.current, plan)) return true
            const title = blockPrimaryIdentity({
              name: plan.name,
              task: plan.task_title ? { title: plan.task_title } : null,
              task_type: latest.task_types?.find(type => type.id === plan.task_type_id),
            })
            const remaining = Math.ceil((start - now) / minute)
            const close = show({
              label: 'Planned Block reminder',
              title,
              detail: remaining > 0 ? `Starts in ${remaining} min` : 'Starting now',
              href: `/day/${calendarIsoDateInTimeZone(plan.start_at, latest.reporting_timezone)}?block=${plan.id}`,
              openLabel: 'Open block',
            })
            if (close) visibleBlocks.set(key, close)
            return Boolean(close)
          })
        }
      }
      knownBlocks = nextKnownBlocks
      for (const [key, close] of visibleBlocks) {
        if (liveKeys.has(key)) continue
        close()
        visibleBlocks.delete(key)
      }
    }

    reconcile.current = tick
    const timer = window.setInterval(tick, 5_000)
    const unsubscribe = repository.subscribe(tick)
    document.addEventListener('visibilitychange', tick)
    return () => {
      active = false
      reconcile.current = null
      window.clearInterval(timer)
      unsubscribe()
      document.removeEventListener('visibilitychange', tick)
      for (const close of visibleBlocks.values()) close()
    }
  }, [enabled])

  useEffect(() => { reconcile.current?.() }, [settings])
}
