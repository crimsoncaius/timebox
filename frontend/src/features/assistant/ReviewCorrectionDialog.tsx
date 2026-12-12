import { useEffect, useRef, useState } from 'react'
import { TaskTypePathCombobox } from '../../components/TaskTypePathCombobox'
import { api, type TaskType } from '../../lib/api'
import { fetchJson } from '../../lib/api/client'
import { zonedLocalDateTimeCandidates } from '../../lib/time'
import { getActivityRepository } from '../activity/activityRepository'
import { resolveZoned, zoned, type Occurrence, type ReviewRow, type ReviewTaskType, type ZonedValue } from './reviewRows'

const message = (error: unknown) => error instanceof Error ? error.message : 'Could not connect. Please try again.'
const asTaskType = (t: ReviewTaskType): TaskType => ({ created_at: '', updated_at: '', ...t })

function ZonedField({ label, value, zone, disabled, onChange }: { label: string; value: ZonedValue; zone: string; disabled: boolean; onChange: (value: ZonedValue) => void }) {
  let candidates: string[] = []
  try { candidates = zonedLocalDateTimeCandidates(value.local, zone) } catch { /* incomplete input */ }
  return <>
    <label>{label}<input disabled={disabled} required type="datetime-local" value={value.local} onChange={e => onChange({ local: e.target.value })} /></label>
    {candidates.length > 1 ? <label>{label} occurrence<select disabled={disabled} required value={value.occurrence ?? ''} onChange={e => onChange({ local: value.local, occurrence: e.target.value as Occurrence })}>
      <option value="">Choose occurrence</option><option value="earlier">Earlier — {candidates[0]}</option><option value="later">Later — {candidates[1]}</option>
    </select></label> : null}
    {value.local && !candidates.length ? <p role="alert">That local time does not exist in {zone}.</p> : null}
  </>
}

/**
 * Corrects a Review row's current record with the interval editor (ADR 0014). Times are edited in the
 * Reporting Time Zone, as on Android and in Day, not the browser's zone. A lost reply retries the exact request.
 */
export function ReviewCorrectionDialog({ row, types, timezone, onClose, onSaved }: { row: ReviewRow; types: ReviewTaskType[]; timezone: string; onClose: () => void; onSaved: () => void }) {
  const record = row.record!
  const [name, setName] = useState(record.name || ''), [type, setType] = useState<number | null>(record.task_type_id)
  const [created, setCreated] = useState<ReviewTaskType[]>([])
  const [start, setStart] = useState(() => zoned(record.start_at, timezone)), [end, setEnd] = useState(() => record.end_at ? zoned(record.end_at, timezone) : null)
  const [busy, setBusy] = useState(false), [error, setError] = useState('')
  const dialog = useRef<HTMLDialogElement>(null), pending = useRef<{ fields: string; body: unknown } | null>(null)
  useEffect(() => {
    const panel = dialog.current
    panel?.showModal()
    return () => { if (panel?.open) panel.close() }
  }, [])
  const taskTypes = [...types, ...created.filter(c => !types.some(t => t.id === c.id))].map(asTaskType)
  async function save() {
    if (type == null) { setError('Choose a Task Type.'); return }
    setBusy(true); setError('')
    try {
      const fields = JSON.stringify([name, type, start, end])
      if (pending.current?.fields !== fields) {
        const startAt = resolveZoned(start, timezone), endAt = end ? resolveZoned(end, timezone) : null
        pending.current = { fields, body: { operation_id: crypto.randomUUID(), revision: row.revision, name: name || null, task_type_id: type, start_at: startAt, end_at: endAt } }
      }
      await fetchJson(`/assistant/reviews/${row.id}/correct`, { method: 'POST', body: JSON.stringify(pending.current.body) }); void getActivityRepository().refresh(); onSaved()
    } catch (e) { setError(message(e)) } finally { setBusy(false) }
  }
  return <dialog ref={dialog} aria-labelledby="correct-activity-heading" onCancel={e => { if (busy) e.preventDefault(); else onClose() }} className="assistant-dialog"><form onSubmit={e => { e.preventDefault(); void save() }}>
    <h2 id="correct-activity-heading">Correct activity</h2><p>You said: “{row.receipt.question}”</p><p>Times in {timezone}.</p>
    <label>Name<input maxLength={500} disabled={busy} value={name} onChange={e => setName(e.target.value)} /></label>
    {busy ? <p>Task Type: {taskTypes.find(t => t.id === type)?.name}</p> : <TaskTypePathCombobox label="Task Type" taskTypes={taskTypes} valueTaskTypeId={type} recommendationEnabled={false}
      onSelectTaskTypeId={setType}
      onCreateTaskTypePath={async path => {
        const next = await api.createTaskType({ name: path })
        setCreated(old => [...old, { id: next.id, name: next.name }])
        return next
      }} />}
    <ZonedField label="Start" value={start} zone={timezone} disabled={busy} onChange={setStart} />
    {end ? <ZonedField label="End" value={end} zone={timezone} disabled={busy} onChange={setEnd} /> : null}
    {error && <p role="alert">{error}</p>}<footer><button type="button" disabled={busy} onClick={onClose}>Cancel</button><button disabled={busy} type="submit">{busy ? 'Saving…' : 'Save correction'}</button></footer>
  </form></dialog>
}
