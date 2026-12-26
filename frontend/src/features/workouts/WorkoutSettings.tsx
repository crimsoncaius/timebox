import { useState } from 'react'
import { Link } from 'react-router-dom'
import { apiResponse } from '../../lib/api/client'
import { SettingsRow } from '../../components/SettingsControls'
import { Field, Sheet, WorkoutSyncStatus } from './WorkoutControls'
import { button, input, muted, primary } from './workoutStyles'
import { prepareRestSound } from './restSound'
import { useWorkouts } from './useWorkouts'
import { reviewComparison } from './workoutPresentation'
import type { Settings, Snapshot, Unit } from './workoutModel'

export function WorkoutPluginSettings() {
  const { context, snapshot } = useWorkouts()
  const [open, setOpen] = useState(false)
  if (!context) return null
  return <div>
    <SettingsRow label="Workouts" description="Log strength workouts and link them to recorded time.">
      {snapshot && <button className={button} type="button" onClick={() => setOpen(true)}>{snapshot.enabled ? 'Configure' : 'Enable'}</button>}
    </SettingsRow>
    <div className="px-3.5"><WorkoutSyncStatus /></div>
    {open && snapshot && <Sheet title={snapshot.enabled ? 'Workout settings' : 'Enable Workouts'} onClose={() => setOpen(false)}>
      <WorkoutSettingsForm snapshot={snapshot} close={() => setOpen(false)} />
    </Sheet>}
  </div>
}

/** The form starts from the pending values, so name what is actually saved while a change is held. */
function HeldSettings() {
  const { context, state } = useWorkouts()
  const held = state?.conflict && state.pending.find(row => row.write.operation_id === state.conflict?.id)?.write
  const saved = context?.store.getServerSnapshot()
  if (held?.action !== 'configure' || !saved) return null
  return <div role="note" className="grid gap-1 rounded-lg bg-warn-surface p-3 text-sm text-warn wrap-anywhere dark:bg-warn-dark-surface dark:text-warn-dark">
    <p>These settings include a change waiting for review. Latest saved values:</p>
    <ul>{reviewComparison(held, saved).map(row => <li key={row.label}>{row.label}: {row.latest}</li>)}</ul>
  </div>
}

export function WorkoutSettingsForm({ snapshot, close }: { snapshot: Snapshot; close: () => void }) {
  const { context } = useWorkouts()
  const [baseline] = useState(snapshot)
  const initial = baseline.settings
  const [settings, setSettings] = useState(initial)
  const [create, setCreate] = useState(!initial.task_type_ids.length)
  const [overrides, setOverrides] = useState(initial.rest_overrides)
  const [overrideExercise, setOverrideExercise] = useState('')
  const [disable, setDisable] = useState(false)
  const [saving, setSaving] = useState(false)
  const [exportError, setExportError] = useState('')
  if (!context) return null
  const { store, alerts, setAlerts } = context
  const update = <K extends keyof Settings>(key: K, value: Settings[K]) => setSettings(previous => ({ ...previous, [key]: value }))

  async function save() {
    setSaving(true)
    try {
      if (!snapshot.enabled) {
        const saved = await store.submit({ action: 'configure', settings: {
          enabled: true, ...(create ? { create_type: 'exercise/gym' } : { task_type_ids: settings.task_type_ids }),
          ...(settings.unit !== initial.unit && { unit: settings.unit }),
        } }, undefined, baseline)
        if (saved) close()
        return
      }
      const draft = { ...settings, names: settings.names.map(name => name.trim()).filter(Boolean), rest_overrides: overrides }
      const patch = Object.fromEntries(Object.entries(draft).filter(([key, value]) => JSON.stringify(initial[key as keyof Settings]) !== JSON.stringify(value)))
      if (!Object.keys(patch).length || await store.submit({ action: 'configure', settings: patch }, undefined, baseline)) close()
    } finally { setSaving(false) }
  }

  async function exportCsv() {
    setExportError('')
    try {
      const response = await apiResponse('/activity/workouts/export.csv')
      if (!response.ok) throw new Error()
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = url
      link.download = 'workouts.csv'
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch { setExportError('Could not export workouts. Reconnect and try again.') }
  }

  return <form className="grid gap-4" onSubmit={event => { event.preventDefault(); void save() }}>
    <HeldSettings />
    {!snapshot.enabled && <fieldset className="grid gap-2 text-sm">
      <legend className="mb-2 font-medium">Link recorded time</legend>
      <label className="flex items-center gap-2"><input type="radio" name="workout-type" checked={create} onChange={() => setCreate(true)} />Use exercise/gym</label>
      <label className="flex items-center gap-2"><input type="radio" name="workout-type" checked={!create} onChange={() => setCreate(false)} />Choose existing Task Types</label>
    </fieldset>}
    {(snapshot.enabled || !create) && <fieldset className="grid gap-2 text-sm">
      <legend className="mb-2 font-medium">Linked Task Types</legend>
      <div className="grid max-h-40 gap-2 overflow-y-auto rounded-lg border border-outline-variant/40 p-2">
        {snapshot.types.length === 0 && <p className={muted}>No Task Types available.</p>}
        {snapshot.types.map(type => <label className="flex items-center gap-2" key={type.id}>
          <input type="checkbox" checked={settings.task_type_ids.includes(type.id)} onChange={event => update('task_type_ids', event.target.checked
            ? [...settings.task_type_ids, type.id] : settings.task_type_ids.filter(id => id !== type.id))} />{type.name}
        </label>)}
      </div>
      {settings.task_type_ids.length > 1 && <Field label="Default Task Type"><select className={input} value={settings.task_type_ids[0]} onChange={event => {
        const id = Number(event.target.value)
        update('task_type_ids', [id, ...settings.task_type_ids.filter(value => value !== id)])
      }}>
        {snapshot.types.filter(type => settings.task_type_ids.includes(type.id)).map(type => <option key={type.id} value={type.id}>{type.name}</option>)}
      </select></Field>}
      {snapshot.enabled && <Link className="w-fit text-accent underline dark:text-accent-dark" to="/task-types" onClick={close}>Rename in Task Types</Link>}
    </fieldset>}
    <Field label="Weight unit"><select className={input} value={settings.unit} onChange={event => update('unit', event.target.value as Unit)}>
      <option value="kg">kg</option><option value="lb">lb</option>
    </select></Field>
    {snapshot.enabled && <>
      <Field label="Workout shortcuts (comma separated)"><input className={input} value={settings.names.join(',')} onChange={event => update('names', event.target.value.split(','))} /></Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Weight increment"><input className={input} type="number" step="0.001" min="0.001" max="10000" required value={settings.increment || ''} onChange={event => update('increment', Number(event.target.value))} /></Field>
        <Field label="Rest (seconds)"><input className={input} type="number" min="0" max="86400" required value={settings.rest_seconds} onChange={event => update('rest_seconds', Number(event.target.value))} /></Field>
      </div>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={settings.auto_rest} onChange={event => update('auto_rest', event.target.checked)} />Start rest after confirming a set</label>
      <Field label="Exercise rest override"><select className={input} value={overrideExercise} onChange={event => setOverrideExercise(event.target.value)}>
        <option value="">Choose exercise</option>
        {Object.entries(snapshot.library).sort((a,b) => a[1].name.localeCompare(b[1].name)).map(([id, exercise]) => <option key={id} value={id}>{exercise.name}{overrides[id] != null ? ' · ' + overrides[id] + 's' : ''}</option>)}
      </select></Field>
      {overrideExercise && <Field label="Override seconds"><input className={input} type="number" min="0" max="86400" placeholder="Use default rest" value={overrides[overrideExercise] ?? ''} onChange={event => {
        const { [overrideExercise]: removed, ...others } = overrides
        void removed
        setOverrides(event.target.value ? { ...others, [overrideExercise]: Number(event.target.value) } : others)
      }} /></Field>}
      <fieldset className="grid gap-3 rounded-lg border border-outline-variant/40 p-3">
        <legend className="px-1 text-sm font-medium">Rest alerts on this device</legend>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={alerts.sound} onChange={event => {
          if (event.target.checked) prepareRestSound()
          setAlerts({ sound: event.target.checked })
        }} />Sound</label>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={alerts.vibration} onChange={event => setAlerts({ vibration: event.target.checked })} />Vibration</label>
      </fieldset>
      <Field label="Log a Habit"><select className={input} value={settings.habit_id ?? ''} onChange={event => update('habit_id', Number(event.target.value) || null)}>
        <option value="">No Habit</option>{snapshot.habits.map(habit => <option key={habit.id} value={habit.id}>{habit.name}</option>)}
      </select></Field>
      {settings.habit_id != null && <>
        <Field label="Minimum workout minutes"><input className={input} required type="number" min="0" max="1440" value={settings.habit_minutes} onChange={event => update('habit_minutes', Number(event.target.value))} /></Field>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={settings.habit_time_only} onChange={event => update('habit_time_only', event.target.checked)} />Count workouts without logged sets</label>
      </>}
      <div className="flex flex-wrap gap-2">
        <button type="button" className={button} onClick={() => void exportCsv()}>Export workouts CSV</button>
        <button type="button" className={button} onClick={() => setDisable(true)}>Disable Workouts</button>
      </div>
      {exportError && <p role="alert">{exportError}</p>}
      {disable && <div className="grid gap-2 rounded-lg bg-warn-surface p-3 text-sm text-warn dark:bg-warn-dark-surface dark:text-warn-dark">
        <p>Disable Workouts? Your workout history will be available when you enable it again.</p>
        <div className="flex gap-2"><button type="button" className={button} onClick={() => setDisable(false)}>Cancel</button>
          <button type="button" className={button} onClick={async () => { if (await store.submit({ action: 'configure', settings: { enabled: false } })) close() }}>Disable</button></div>
      </div>}
    </>}
    <div className="flex justify-end gap-2"><button type="button" className={button} onClick={close}>Cancel</button>
      <button className={primary} disabled={saving || ((snapshot.enabled || !create) && !settings.task_type_ids.length)}>{snapshot.enabled ? 'Save settings' : 'Enable Workouts'}</button>
    </div>
  </form>
}
