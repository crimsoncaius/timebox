import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, type DueReminder } from '../lib/api'
import { TransientFeedback } from './TransientFeedback'
import { browserNotificationsAllowed, useLocalReminderDelivery, type ReminderPresentation } from './useLocalReminderDelivery'

type Toast = ReminderPresentation & { key: number; close: () => void }

export function ReminderWatcher() {
  const navigate = useNavigate()
  const [toasts, setToasts] = useState<Toast[]>([])
  const seen = useRef(new Set<string>())
  const inFlight = useRef(new Set<string>())
  const nextKey = useRef(0)

  const present = useCallback((reminder: ReminderPresentation) => {
    if (document.visibilityState === 'visible') {
      const key = nextKey.current++
      const close = () => {
        window.clearTimeout(timer)
        setToasts((current) => current.filter((toast) => toast.key !== key))
      }
      const timer = window.setTimeout(close, 12_000)
      setToasts((current) => [...current, { ...reminder, key, close }])
      return close
    }
    if (!browserNotificationsAllowed()) return null
    let notification: Notification
    try {
      notification = new Notification(reminder.notificationTitle ?? reminder.title, {
        body: reminder.notificationTitle ? reminder.title : reminder.detail,
      })
    } catch { return null }
    notification.onclick = () => {
      window.focus()
      navigate(reminder.href)
      notification.close()
    }
    return () => notification.close()
  }, [navigate])
  useLocalReminderDelivery(present)

  const deliver = useCallback(
    async (reminder: DueReminder) => {
      const occurrence = `${reminder.id}:${reminder.reminder_at}`
      if (seen.current.has(occurrence) || inFlight.current.has(occurrence)) return
      if (document.visibilityState !== 'visible' && !browserNotificationsAllowed()) return
      inFlight.current.add(occurrence)
      let token: string
      try {
        token = (await api.claimReminder(reminder.id, reminder.reminder_at)).token
      } catch {
        inFlight.current.delete(occurrence)
        return
      }
      try {
        if (!present({
          label: 'Reminder',
          notificationTitle: 'Battle Plan reminder',
          title: reminder.title,
          href: `/battle-plan?task=${reminder.id}`,
          openLabel: 'Open task',
        })) {
          await api.releaseReminder(reminder.id, reminder.reminder_at, token)
          return
        }
      } catch {
        try { await api.releaseReminder(reminder.id, reminder.reminder_at, token) } catch { /* Claim expires. */ }
        return
      } finally {
        inFlight.current.delete(occurrence)
      }
      seen.current.add(occurrence)
      try {
        await api.acknowledgeReminder(reminder.id, reminder.reminder_at, token)
      } catch {
        // Handoff already happened. Avoid another display in this tab session.
      }
    },
    [present],
  )

  useEffect(() => {
    let active = true
    const poll = async () => {
      try {
        const reminders = await api.dueReminders()
        if (active) await Promise.all(reminders.map(deliver))
      } catch {
        // The feature remains quiet while the backend is unavailable.
      }
    }
    void poll()
    const timer = window.setInterval(() => void poll(), 60_000)
    const onVisible = () => { if (document.visibilityState === 'visible') void poll() }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      active = false
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [deliver])

  if (toasts.length === 0) return null
  return (
    <div className="feedback-reminders" aria-live="polite">
      {toasts.map((toast) => (
        <TransientFeedback
          key={toast.key}
          role="group"
          onDismiss={toast.close}
          dismissLabel="Dismiss reminder"
          title={
            <button
              type="button"
              className="feedback-reminder-link"
              onClick={() => { toast.close(); navigate(toast.href) }}
            >
              <span className="feedback-reminder-label">{toast.label}</span>
              <span className="feedback-reminder-title">{toast.title}</span>
              <span className="feedback-reminder-open">{toast.openLabel}</span>
            </button>
          }
          detail={toast.detail}
        />
      ))}
    </div>
  )
}
