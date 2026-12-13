import { CalendarDateField } from '../../components/CalendarDateField'
import { defaultReminderIso, formatPlannedDate, isoToZonedLocal } from '../../lib/battlePlan'
import { addDaysIso } from '../../lib/time'

const inputClass = 'min-w-0 rounded-lg border border-[var(--task-detail-input-border)] bg-[var(--task-detail-input-surface)] px-3 py-2 text-sm text-[var(--task-detail-primary)] outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:opacity-40'
const actionClass = 'rounded-full px-2.5 py-1.5 text-xs font-medium text-on-surface-variant hover:bg-surface-container focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent'

export function TaskScheduleEditor({ label, value, today, timezone, onChange, error }: {
  label: 'Deadline' | 'Reminder'
  value: string
  today: string
  timezone: string
  onChange: (value: string) => void
  error?: string | null
}) {
  const reminder = label === 'Reminder'
  const [date, time = ''] = value.split('T')
  const chooseDate = (next: string) => {
    if (!next) {
      onChange('')
      return
    }
    let nextTime = time
    if (reminder && !nextTime) {
      const suggested = isoToZonedLocal(defaultReminderIso(new Date().toISOString(), timezone), timezone)
      nextTime = next === suggested.slice(0, 10) ? suggested.slice(11) : '09:00'
      if (!date && typeof Notification !== 'undefined' && Notification.permission === 'default') {
        void Notification.requestPermission().catch(() => {})
      }
    }
    onChange(nextTime ? `${next}T${nextTime}` : next)
  }

  return (
    <section aria-label={label} className="border-t border-[var(--task-detail-divider)]">
      <details className="group">
        <summary aria-label={`Edit ${label.toLowerCase()}`} className="flex min-h-10 cursor-pointer list-none items-center justify-between gap-2 rounded-md px-1 text-sm focus-visible:outline-2 focus-visible:outline-accent">
          <span>{label}</span>
          <span className="flex items-center gap-1 text-xs text-on-surface-variant">
            {date ? formatPlannedDate(date, today) : 'Add'}
            {time ? ` · ${time}` : ''}
            <span className="material-symbols-outlined text-[16px] group-open:rotate-180" aria-hidden>expand_more</span>
          </span>
        </summary>
        <div className="space-y-2 pb-3">
      <div role="group" aria-label={`${label} quick dates`} className="flex flex-wrap gap-1">
        {([
          ['Today', today],
          ['Tomorrow', addDaysIso(today, 1)],
          ['Next week', addDaysIso(today, 7)],
        ]).map(([name, day]) => (
          <button
            key={name}
            type="button"
            aria-pressed={date === day}
            className={`${actionClass} ${date === day ? 'bg-accent-tint text-accent dark:bg-accent-dark-tint dark:text-accent-dark' : 'bg-surface-container-low'}`}
            onClick={() => chooseDate(day)}
          >
            {name}
          </button>
        ))}
      </div>
      <CalendarDateField label={`${label} date`} value={date} onChange={chooseDate} className={inputClass} />
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-2 text-xs text-on-surface-variant">
          <span>Time{!reminder ? ' (optional)' : ''}</span>
          <input
            aria-label={`${label} time`}
            type="time"
            value={time}
            disabled={!date}
            required={reminder && Boolean(date)}
            onChange={(event) => onChange(event.target.value ? `${date}T${event.target.value}` : date)}
            className={inputClass}
          />
        </label>
        {!reminder && time && <button type="button" className={actionClass} onClick={() => onChange(date)}>Remove time</button>}
      </div>
      {date && <button type="button" className={actionClass} onClick={() => chooseDate('')}>Clear {label.toLowerCase()}</button>}
          <p className="text-xs text-on-surface-variant">Dates and times use {timezone}.</p>
        </div>
      </details>
      {error && <p role="alert" className="pb-2 text-xs text-error dark:text-red-300">{error}</p>}
    </section>
  )
}
