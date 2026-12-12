import { useState } from 'react'
import { SettingsRow, SettingsToggle, settingsInputClassName } from '../../components/SettingsControls'
import { DAILY_REMINDER_KINDS, DAILY_REMINDERS, PLANNED_BLOCK_LEADS, updateLocalReminderSetting, useLocalReminderSettings } from './localReminders'

export function LocalReminderSettings() {
  const settings = useLocalReminderSettings()
  const [error, setError] = useState(false)
  const save: typeof updateLocalReminderSetting = (kind, change) => {
    try {
      updateLocalReminderSetting(kind, change)
      setError(false)
    } catch { setError(true) }
  }

  return <>
    {DAILY_REMINDER_KINDS.map((kind) => {
      const { label } = DAILY_REMINDERS[kind]
      const { enabled, time } = settings[kind]
      return (
        <SettingsRow key={kind} label={label} description={enabled ? 'Daily in this device’s time zone' : 'Off'}>
          <input
            type="time"
            aria-label={`${label} time`}
            value={time}
            disabled={!enabled}
            onChange={(event) => { if (event.target.value) save(kind, { time: event.target.value }) }}
            className={settingsInputClassName}
          />
          <SettingsToggle label={label} checked={enabled} onChange={(value) => save(kind, { enabled: value })} />
        </SettingsRow>
      )
    })}
    <SettingsRow label="Remind me before Planned Blocks" description="One lead time applies to all Planned Blocks">
      <select
        aria-label="Planned Block reminder lead time"
        className={settingsInputClassName}
        disabled={!settings.plannedBlocks.enabled}
        value={settings.plannedBlocks.leadMinutes}
        onChange={(event) => save('plannedBlocks', { leadMinutes: Number(event.target.value) })}
      >
        {PLANNED_BLOCK_LEADS.map((minutes) => (
          <option key={minutes} value={minutes}>{minutes === 0 ? 'At start' : `${minutes} min before`}</option>
        ))}
      </select>
      <SettingsToggle
        label="Remind me before Planned Blocks"
        checked={settings.plannedBlocks.enabled}
        onChange={(value) => save('plannedBlocks', { enabled: value })}
      />
    </SettingsRow>
    {error && <p role="alert" className="px-4 text-sm text-error">Could not save reminders in this browser.</p>}
  </>
}
