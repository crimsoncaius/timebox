import { useState } from 'react'
import { SettingsRow, settingsInputClassName } from '../../components/SettingsControls'
type Channels = Record<string, Record<string, boolean>>
export type Options = {
  timezone: string
  duration: number
  channels: Channels
  overrides: Channels
  labels: Record<string, string>
  quiet: boolean
  start: string
  end: string
  days: number[]
  exceptions: string[]
  planning: boolean
  daily_review: boolean
  planning_time: string
  daily_review_time: string
  block: boolean
  lead: number
  habits: Record<string, string>
  habit_names: Record<string, string>
}
export function DeliveryOptions({
  options: o,
  save,
  reminders,
}: {
  options: Options
  save: (patch: object) => void
  reminders: boolean
}) {
  const [device, setDevice] = useState(false)
  const labels = Object.entries(o.labels).filter(
    ([k]) => reminders || !['task', 'planning', 'daily_review', 'block', 'habit'].includes(k),
  )
  const time = (name: string, value: string, label: string, category = '') => (
    <input
      className={settingsInputClassName}
      type="time"
      aria-label={label}
      value={value}
      onChange={(e) => {
        if (e.target.value) save({ name, value: e.target.value, category })
      }}
    />
  )
  const toggle = (
    name: string,
    label: string,
    on: boolean,
    category = '',
    off: unknown = false,
    enabled: unknown = true,
  ) => (
    <input
      type="checkbox"
      aria-label={label}
      checked={on}
      className="size-4 accent-current"
      onChange={(e) => save({ name, category, value: e.target.checked ? enabled : off })}
    />
  )
  return (
    <>
      <SettingsRow label="Banner duration" description="Pauses while you interact.">
        <select
          aria-label="Banner duration"
          className={settingsInputClassName}
          value={o.duration}
          onChange={(e) => save({ name: 'duration', value: Number(e.target.value) })}
        >
          {[3, 5, 10, 0].map((n) => (
            <option key={n} value={n}>
              {n ? n + ' seconds' : 'Until dismissed'}
            </option>
          ))}
        </select>
      </SettingsRow>
      <details className="border-t border-outline-variant/25 px-4 py-3">
        <summary className="cursor-pointer text-sm font-medium">Delivery by category</summary>
        <p className="my-2 text-xs">
          Running commands and decisions stay in the centre. System alerts require permission.
        </p>
        <select
          aria-label="Change settings for"
          className={settingsInputClassName}
          value={device ? 'device' : 'account'}
          onChange={(e) => setDevice(e.target.value === 'device')}
        >
          <option value="account">All devices</option>
          <option value="device">This device</option>
        </select>
        <div className="overflow-x-auto">
          <table className="mt-2 w-full text-sm">
            <thead>
              <tr>
                <th className="text-left">Category</th>
                <th>Centre</th>
                <th>In-app</th>
                <th>System</th>
              </tr>
            </thead>
            <tbody>
              {labels.map(([category, label]) => (
                <tr key={category} className="border-t border-outline-variant/20">
                  <th className="py-3 text-left font-normal">{label}</th>
                  {['centre', 'banner', 'system'].map((channel, i) => {
                    const name = label + ' · ' + ['Centre', 'In-app', 'System'][i]
                    const inherited = o.channels[category]?.[channel] ?? true
                    const change = (value: boolean | null) =>
                      save({ name: 'channel', category, channel, device, value })
                    return (
                      <td key={channel} className="px-1 text-center">
                        {device ? (
                          <select
                            className="my-1 min-h-9 max-w-28 rounded border border-outline-variant/50 px-1 text-xs"
                            aria-label={name}
                            value={String(o.overrides[category]?.[channel] ?? 'default')}
                            onChange={(e) =>
                              change(e.target.value === 'default' ? null : e.target.value === 'true')
                            }
                          >
                            <option value="default">Default ({inherited ? 'on' : 'off'})</option>
                            <option value="true">On</option>
                            <option value="false">Off</option>
                          </select>
                        ) : (
                          <input
                            className="size-4 accent-current"
                            type="checkbox"
                            aria-label={name}
                            checked={inherited}
                            onChange={(e) => change(e.target.checked)}
                          />
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
      <SettingsRow
        label="Quiet hours"
        description={o.timezone + ' · Work continues. Review one summary when quiet hours end.'}
      >
        {toggle('quiet', 'Quiet hours', o.quiet)}
      </SettingsRow>
      {o.quiet && (
        <div className="px-4 pb-4 text-sm">
          <div className="flex flex-wrap items-center gap-3">
            {time('start', o.start, 'Quiet hours start')} to {time('end', o.end, 'Quiet hours end')}
          </div>
          <div className="my-3 flex flex-wrap gap-3">
            {['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((d, i) => (
              <label key={d} className="flex items-center gap-1">
                {toggle('day', d, o.days.includes(i), String(i))}
                {d}
              </label>
            ))}
          </div>
          <details>
            <summary className="cursor-pointer">Allow during quiet hours</summary>
            {labels.map(([k, l]) => (
              <label key={k} className="mt-2 flex items-center gap-2">
                {toggle('exception', 'Allow ' + l, o.exceptions.includes(k), k)}
                {l}
              </label>
            ))}
          </details>
        </div>
      )}
      {reminders && (
        <details id="account-reminders" className="border-t border-outline-variant/25 px-4 py-3">
          <summary className="cursor-pointer text-sm font-medium">Reminder schedules</summary>
          <p className="my-2 text-xs">
            {o.timezone} · Set a Task reminder in the Task editor. Delivery is best effort while online.
          </p>
          {(['planning', 'daily_review', 'block'] as const).map((k) => (
            <SettingsRow key={k} label={o.labels[k]}>
              <div className="flex items-center gap-3">
                {o[k] &&
                  (k === 'block' ? (
                    <select
                      aria-label="Lead time"
                      className={settingsInputClassName}
                      value={o.lead}
                      onChange={(e) => save({ name: 'lead', value: Number(e.target.value) })}
                    >
                      {[0, 1, 5, 10, 15, 30].map((n) => (
                        <option value={n} key={n}>
                          {n ? n + ' min before' : 'At start'}
                        </option>
                      ))}
                    </select>
                  ) : (
                    time(
                      k + '_time',
                      k === 'planning' ? o.planning_time : o.daily_review_time,
                      o.labels[k] + ' time',
                    )
                  ))}
                {toggle(k, o.labels[k], o[k])}
              </div>
            </SettingsRow>
          ))}
          {Object.entries(o.habit_names).map(([k, l]) => (
            <SettingsRow key={k} label={l} description="Habit reminder">
              <div className="flex items-center gap-3">
                {o.habits[k] && time('habit', o.habits[k], l + ' reminder time', k)}
                {toggle('habit', l, !!o.habits[k], k, null, '09:00')}
              </div>
            </SettingsRow>
          ))}
        </details>
      )}
    </>
  )
}
