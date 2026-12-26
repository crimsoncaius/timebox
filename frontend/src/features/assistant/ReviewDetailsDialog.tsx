import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Link } from 'react-router-dom'
import { fetchJson } from '../../lib/api/client'
import { errorMessage } from '../../lib/errors'
import { formatDuration } from '../../lib/duration'
import { getActivityRepository } from '../activity/activityRepository'
import { canCorrectReview, isStopReview, reviewDay, reviewEventTime, reviewIdentity as identity, type ReviewRow } from './reviewRows'
import './proposals.css'

/** Android's Day-sheet view of one Review row: the current Actual Block, the command, and the original recording. */
export function ReviewDetailsDialog({ row, zone, onAdjust, onClose, onReviewed }: {
  row: ReviewRow; zone: string; onAdjust: () => void; onClose: () => void; onReviewed: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const repository = getActivityRepository()
  const unsynced = useSyncExternalStore(repository.subscribe, repository.hasPendingRecording)
  const [history, setHistory] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  async function acknowledge() {
    setSaving(true)
    setError('')
    try {
      const items = [{ id: row.id, revision: row.revision }]
      await repository.reviewWrite(() => fetchJson('/assistant/reviews/acknowledge', { method: 'POST', body: JSON.stringify({ items }) }))
      onReviewed()
    } catch (cause) {
      setError(errorMessage(cause, 'Could not mark reviewed. Reopen the receipt to check for changes.'))
      setSaving(false)
    }
  }
  useEffect(() => {
    const panel = dialog.current
    panel?.showModal()
    return () => { if (panel?.open) panel.close() }
  }, [])
  const original = row.receipt.record, current = row.record, shown = current ?? original
  const clock = (value: string) => new Intl.DateTimeFormat('en-GB', { timeZone: zone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(value))
  const date = (value: string) => new Intl.DateTimeFormat('en-GB', { timeZone: zone, weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(value))
  const moment = (value: string | null | undefined) => value ? new Intl.DateTimeFormat(undefined, { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) : 'Unknown'
  const end = shown.end_at
  const endText = end ? (reviewDay(end, zone) === reviewDay(shown.start_at, zone) ? clock(end) : `${new Intl.DateTimeFormat('en-GB', { timeZone: zone, day: 'numeric', month: 'short' }).format(new Date(end))} · ${clock(end)}`)
    : current ? 'Running' : 'Running when recorded'
  const minutes = end ? Math.max(0, Math.floor((Date.parse(end) - Date.parse(shown.start_at)) / 60000)) : null
  const verb = isStopReview(row) ? 'Stopped' : 'Started'
  const correctable = canCorrectReview(row)
  return <dialog ref={dialog} aria-labelledby={`review-details-${row.id}`} onCancel={event => saving ? event.preventDefault() : onClose()} className="assistant-dialog assistant-review-details">
    <p><small>{current ? 'Actual block' : 'Originally recorded'}</small></p>
    <h2 id={`review-details-${row.id}`}>{clock(shown.start_at)} – {endText}</h2>
    <p>{date(shown.start_at)} · {zone}{minutes != null ? ` · ${formatDuration(minutes)}` : ''}</p>
    <h3>{identity(shown)}</h3>{identity(shown) !== shown.task_type.name ? <p>{shown.task_type.name}</p> : null}
    <dl><dt>You said</dt><dd>“{row.receipt.question}”</dd><dt>{verb} at</dt><dd>{moment(reviewEventTime(row))}</dd></dl>
    {!correctable ? <p>This event no longer has one editable record. Inspect it in Day.</p> : row.outcome && row.outcome !== 'applied' ? <p>Changed by later activity</p> : null}
    {row.changed_since_review ? <p>Changed since you reviewed it</p> : null}
    <button type="button" aria-expanded={history} onClick={() => setHistory(h => !h)}>{history ? 'Hide original recording' : 'Originally recorded'}</button>
    {history ? <div><p>{identity(original)}{identity(original) !== original.task_type.name ? ` · ${original.task_type.name}` : ''}</p>
      <p>{verb} at {moment(row.receipt.effective_at ?? (isStopReview(row) ? original.end_at : original.start_at))}</p></div> : null}
    {unsynced && <p role="status">Activity changes are waiting to sync. Review is available after sync.</p>}
    {error && <p role="alert" className="change-history-error">{error}</p>}
    <footer>
      <Link to={`/day/${reviewDay(shown.start_at, zone)}`} onClick={onClose}>Open day →</Link>
      <button type="button" disabled={saving} onClick={onClose}>Close</button>
      {correctable && <button type="button" disabled={saving || unsynced} onClick={onAdjust}>Adjust</button>}
      {!row.reviewed && <button type="button" disabled={saving || unsynced} onClick={() => void acknowledge()}>{saving ? 'Marking reviewed…' : 'Looks right'}</button>}
    </footer>
  </dialog>
}
