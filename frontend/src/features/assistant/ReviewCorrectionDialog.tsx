import { useEffect, useRef, useState } from 'react'
import { TaskTypePathCombobox } from '../../components/TaskTypePathCombobox'
import { api, type TaskType } from '../../lib/api'
import { fetchJson, isWriteRejection } from '../../lib/api/client'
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
 * Reporting Time Zone, as on Android and in Day, not the browser's zone. A lost reply locks the draft and
 * retries the exact request until its outcome is known.
 */
export function ReviewCorrectionDialog({ row, types, timezone, onClose, onSaved }: { row: ReviewRow; types: ReviewTaskType[]; timezone: string; onClose: (unconfirmed: boolean) => void; onSaved: () => void }) {
  const record = row.record!
  const [name, setName] = useState(record.name || ''), [type, setType] = useState<number | null>(record.task_type_id)
  const [created, setCreated] = useState<ReviewTaskType[]>([])
  const [start, setStart] = useState(() => zoned(record.start_at, timezone)), [end, setEnd] = useState(() => record.end_at ? zoned(record.end_at, timezone) : null)
  const [busy, setBusy] = useState(false), [error, setError] = useState('')
  const dialog = useRef<HTMLDialogElement>(null), closing = useRef(false)
  const [pending, setPending] = useState<string | null>(null), [confirming, setConfirming] = useState(false)
  useEffect(() => {
    const panel = dialog.current
    closing.current = false
    panel?.showModal()
    return () => { closing.current = true; if (panel?.open) panel.close() }
  }, [])
  const taskTypes = [...types, ...created.filter(c => !types.some(t => t.id === c.id))].map(asTaskType)
  const edited = (value: ZonedValue, saved: string) => {
    const original = zoned(saved, timezone)
    return value.local !== original.local || value.occurrence !== original.occurrence
  }
  const dirty = name !== (record.name || '') || type !== record.task_type_id || edited(start, record.start_at) ||
    (!!end && !!record.end_at && edited(end, record.end_at))
  const locked = busy || pending !== null
  function requestClose() {
    if (busy) return
    if (confirming) setConfirming(false)
    else if (dirty || pending !== null) setConfirming(true)
    else onClose(false)
  }
  async function save() {
    if (type == null) { setError('Choose a Task Type.'); return }
    setBusy(true); setError('')
    try {
      const body = pending ?? JSON.stringify({ operation_id: crypto.randomUUID(), revision: row.revision, name: name || null, task_type_id: type,
        start_at: resolveZoned(start, timezone), end_at: end ? resolveZoned(end, timezone) : null })
      const repository = getActivityRepository()
      await repository.reviewWrite(async () => {
        // Once sent, only the exact request may be repeated until the server answers.
        setPending(body)
        try { await fetchJson(`/assistant/reviews/${row.id}/correct`, { method: 'POST', body }) }
        catch (e) { if (isWriteRejection(e)) setPending(null); throw e }
      })
      void repository.refresh(); onSaved()
    } catch (e) { setError(message(e)) } finally { setBusy(false) }
  }
  return <dialog ref={dialog} aria-labelledby="correct-activity-heading" className="assistant-dialog"
    onCancel={e => { if (e.target !== e.currentTarget) return; e.preventDefault(); requestClose() }}
    onClose={e => {
      // A browser can force a repeated Escape through onCancel. Keep the draft and ask.
      if (closing.current || e.target !== e.currentTarget || e.currentTarget.open) return
      e.currentTarget.showModal()
      if (!busy && !confirming) requestClose()
    }}>
    {confirming && <>
      <h2 id="correct-activity-heading">{pending !== null ? 'Close before checking the save?' : 'Discard correction?'}</h2>
      <p>{pending !== null ? 'The save may have completed. Closing does not cancel it. Return to Review to reload the current result.' : 'Your unsaved changes will be lost.'}</p>
      <footer><button type="button" onClick={() => onClose(pending !== null)}>{pending !== null ? 'Close' : 'Discard correction'}</button>
        <button type="button" autoFocus onClick={() => setConfirming(false)}>{pending !== null ? 'Keep checking' : 'Keep editing'}</button></footer>
    </>}
    <form hidden={confirming} onSubmit={e => { e.preventDefault(); void save() }}>
    <h2 id={confirming ? undefined : 'correct-activity-heading'}>Correct activity</h2><p>You said: “{row.receipt.question}”</p><p>Times in {timezone}.</p>
    <label>Name<input maxLength={500} disabled={locked} value={name} onChange={e => setName(e.target.value)} /></label>
    {locked ? <p>Task Type: {taskTypes.find(t => t.id === type)?.name}</p> : <TaskTypePathCombobox label="Task Type" taskTypes={taskTypes} valueTaskTypeId={type} recommendationEnabled={false}
      onSelectTaskTypeId={setType}
      onCreateTaskTypePath={async path => {
        const next = await api.createTaskType({ name: path })
        setCreated(old => [...old, { id: next.id, name: next.name }])
        return next
      }} />}
    <ZonedField label="Start" value={start} zone={timezone} disabled={locked} onChange={setStart} />
    {end ? <ZonedField label="End" value={end} zone={timezone} disabled={locked} onChange={setEnd} /> : null}
    {pending !== null && !busy && <p>The save may have completed. Retry to check it before making another change.</p>}
    {error && <p role="alert">{error}</p>}<footer><button type="button" disabled={busy} onClick={requestClose}>{pending !== null ? 'Close' : 'Cancel'}</button><button disabled={busy} type="submit">{busy ? 'Saving…' : pending !== null ? 'Retry save' : 'Save correction'}</button></footer>
  </form></dialog>
}
