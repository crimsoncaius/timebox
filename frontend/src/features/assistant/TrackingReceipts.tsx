import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Link } from 'react-router-dom'
import { fetchJson } from '../../lib/api/client'
import { errorMessage } from '../../lib/errors'
import { getActivityRepository } from '../activity/activityRepository'
import { canCorrectReview, reviewDay, reviewIdentity, type ReviewPage, type ReviewRow } from './reviewRows'

export type OpenReceipt = { row: ReviewRow; page: ReviewPage; mode: 'details' | 'correct' }

export function TrackingReceipts({ reviewed, refreshKey, onOpen, onTimezone }: {
  reviewed: boolean
  refreshKey: number
  onOpen: (receipt: OpenReceipt) => void
  onTimezone: (zone: string) => void
}) {
  const repository = getActivityRepository()
  const unsynced = useSyncExternalStore(repository.subscribe, repository.hasPendingRecording)
  const wasUnsynced = useRef(unsynced)
  const [page, setPage] = useState<ReviewPage | null>(null)
  const [selected, setSelected] = useState(new Set<number>())
  const [loading, setLoading] = useState(true)
  const [acknowledging, setAcknowledging] = useState(false)
  const [error, setError] = useState('')
  const loadId = useRef(0)
  const load = useCallback(async (before: number | null = null) => {
    const id = ++loadId.current
    setLoading(true)
    setError('')
    try {
      const data = await fetchJson<ReviewPage>(`/assistant/reviews?reviewed=${reviewed}${before != null ? `&before=${before}` : ''}`)
      if (id !== loadId.current) return
      onTimezone(data.timezone)
      setPage(current => {
        const items = new Map((before == null ? [] : current?.items ?? []).map(row => [row.id, row]))
        for (const row of data.items) if (!items.has(row.id)) items.set(row.id, row)
        return { ...data, items: [...items.values()] }
      })
      if (before == null) setSelected(new Set())
    } catch (cause) {
      if (id === loadId.current) setError(errorMessage(cause, 'Could not load tracking receipts.'))
    } finally {
      if (id === loadId.current) setLoading(false)
    }
  }, [onTimezone, reviewed])

  useEffect(() => {
    void load()
    return () => { loadId.current += 1 }
  }, [load, refreshKey])

  useEffect(() => {
    // The synced change may have edited or removed a listed recording.
    if (wasUnsynced.current && !unsynced) void load()
    wasUnsynced.current = unsynced
  }, [load, unsynced])

  const zone = page?.timezone ?? 'UTC'
  const busy = loading || acknowledging
  const dateTime = new Intl.DateTimeFormat(undefined, { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' })
  const time = (value: string | null) => value ? dateTime.format(new Date(value)) : 'Still running'
  const selectableIds = page?.items.slice(0, 50).map(row => row.id) ?? []
  const allSelected = selectableIds.length > 0 && selectableIds.every(id => selected.has(id))

  async function acknowledge() {
    if (!page) return
    setAcknowledging(true)
    setError('')
    try {
      const items = page.items.filter(row => selected.has(row.id)).map(({ id, revision }) => ({ id, revision }))
      await repository.reviewWrite(() => fetchJson('/assistant/reviews/acknowledge', { method: 'POST', body: JSON.stringify({ items }) }))
      await load()
    } catch (cause) {
      setError(errorMessage(cause, 'Could not mark the tracking receipts reviewed.'))
    } finally {
      setAcknowledging(false)
    }
  }

  return <section className="assistant-review-group" aria-label={reviewed ? 'Reviewed tracking receipts' : 'Tracking receipts'}>
    <h3 className="assistant-review-group-title">{reviewed ? 'Reviewed tracking receipts' : 'Tracking receipts'}</h3>
    {error && <p role="alert" className="change-history-error">{error}</p>}
    {unsynced && <div className="change-history-empty">
      <p role="status">Activity changes are waiting to sync. Review is available after sync.</p>
      <button type="button" onClick={() => void repository.refresh()}>Retry sync</button>
    </div>}
    {busy && <p role="status" className="change-history-empty">{acknowledging ? 'Marking tracking receipts reviewed…' : 'Loading tracking receipts…'}</p>}
    {!reviewed && !!page?.items.length && <div className="assistant-selection">
      <label><input type="checkbox" disabled={busy} checked={allSelected} onChange={event => setSelected(event.target.checked ? new Set(selectableIds) : new Set())} /> {page.items.length > 50 ? 'Select first 50' : 'Select loaded'}</label>
      <button type="button" disabled={busy || unsynced || !selected.size} onClick={() => void acknowledge()}>Mark reviewed ({selected.size})</button>
    </div>}
    {page && !busy && !error && page.items.length === 0 && <p className="change-history-empty">{reviewed ? 'No reviewed activity yet' : 'No recorded activities to review'}</p>}
    {page?.items.map(row => {
      const record = row.record ?? row.receipt.record
      return <article key={row.id} className="assistant-review-row">
        {!reviewed && <input aria-label={`Select ${row.receipt.question}`} type="checkbox" disabled={busy || (selected.size >= 50 && !selected.has(row.id))} checked={selected.has(row.id)} onChange={event => {
          const checked = event.target.checked
          setSelected(current => {
            const next = new Set(current)
            if (checked) next.add(row.id)
            else next.delete(row.id)
            return next
          })
        }} />}
        <div>
          <blockquote>“{row.receipt.question}”</blockquote>
          <h4><span>{row.receipt.action}</span> {reviewIdentity(record)}</h4>
          <p>{record.task_type.name} · {time(record.start_at)} → {time(record.end_at)}</p>
          {!row.record && <p>This activity was removed or split. Inspect it in Day.</p>}
          {row.changed_since_review && <p>Changed since you reviewed it.</p>}
          <details><summary>Originally recorded</summary><p>{reviewIdentity(row.receipt.record)} · {time(row.receipt.record.start_at)} → {row.receipt.record.end_at ? time(row.receipt.record.end_at) : 'Running when recorded'}</p></details>
          <div className="assistant-row-actions">
            <button type="button" aria-haspopup="dialog" disabled={busy} onClick={() => onOpen({ row, page, mode: 'details' })}>Details</button>
            <button type="button" aria-haspopup="dialog" disabled={!canCorrectReview(row) || busy || unsynced} onClick={() => onOpen({ row, page, mode: 'correct' })}>Correct</button>
            <Link to={`/day/${reviewDay(record.start_at, zone)}`}>Open day →</Link>
          </div>
        </div>
      </article>
    })}
    {page?.next_before != null && <button type="button" disabled={busy} onClick={() => void load(page.next_before)}>Earlier activity</button>}
  </section>
}
