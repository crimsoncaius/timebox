import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { fetchJson } from '../../lib/api/client'

type Failure = {
  id: string; command: string | null; occurred_at: string; reason: string; status: string;
  dismissed: boolean; recorded_at: string | null; review_id: number | null;
  history: { at: string; command: string | null; reason: string }[];
}
type FailurePage = { items: Failure[]; next_before: string | null }

export function QuickFailures({ history, timezone, refreshKey = 0 }: { history: boolean; timezone: string; refreshKey?: number }) {
  const [page, setPage] = useState<FailurePage | null>(null)
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const request = useRef(0)
  const dismissed = useRef(new Set<string>())

  const load = useCallback(async (before: string | null = null) => {
    const requestId = ++request.current
    const params = new URLSearchParams({ history: String(history) })
    if (before != null) params.set('before', before)
    setLoading(true)
    setError('')
    try {
      const data = await fetchJson<FailurePage>(`/assistant/quick-failures?${params}`)
      if (requestId !== request.current) return
      setPage(current => {
        const items = new Map((before == null ? [] : current?.items ?? []).map(item => [item.id, item]))
        for (const item of data.items) {
          if (history || !dismissed.current.has(item.id)) items.set(item.id, item)
        }
        return { ...data, items: [...items.values()] }
      })
    } catch {
      if (requestId === request.current) setError(before == null ? 'Could not load command history.' : 'Could not load earlier commands.')
    } finally {
      if (requestId === request.current) setLoading(false)
    }
  }, [history])

  useEffect(() => {
    void load()
    return () => { request.current += 1 }
  }, [load, refreshKey])

  async function dismiss(id: string) {
    setBusy(true)
    setError('')
    try {
      await fetchJson(`/assistant/quick-failures/${id}/dismiss`, { method: 'POST', body: '{}' })
      dismissed.current.add(id)
      setPage(old => old && { ...old, items: old.items.filter(item => item.id !== id) })
    } catch { setError('Could not dismiss this command. Try again.') }
    finally { setBusy(false) }
  }
  const date = (value: string) => new Intl.DateTimeFormat('en-CA', { timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(Date.parse(value) === 0 ? new Date() : new Date(value))
  const time = (value: string) => Date.parse(value) === 0 ? 'Original time unavailable' : new Intl.DateTimeFormat(undefined, { timeZone: timezone, dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
  return <section aria-label="Quick Tracking commands" className="assistant-review-group">
    <h3 className="assistant-review-group-title">{history ? 'Quick Tracking command history' : 'Quick Tracking commands needing attention'}</h3>
    {error && <p role="alert" className="change-history-error">{error}</p>}
    {loading && <p role="status" className="change-history-empty">Loading Quick Tracking commands…</p>}
    {page && !loading && !error && !page.items.length && <p className="change-history-empty">{history ? 'No past Quick Tracking commands.' : 'No Quick Tracking commands need attention.'}</p>}
    {page?.items.map(item => <article className="assistant-review-row" key={item.id}><div>
      <blockquote>{item.command ? `“${item.command}”` : 'No transcript captured'}</blockquote>
      <p>{time(item.occurred_at)}</p><p>{item.reason}</p>
      {item.status === 'uncertain' && <p>Waiting to check recording. Reconnect the originating phone before retrying.</p>}
      {!history && <p>{item.command ? 'Retry on the originating phone. If it is unavailable, correct the activity in Day.' : 'Speak again on the originating phone.'}</p>}
      {item.history.length > 0 && <details><summary>Attempt history</summary>{item.history.map((event, index) => <div key={index}><p>{time(event.at)} · {event.command || 'No transcript captured'}</p><p>{event.reason}</p></div>)}</details>}
      <div className="assistant-row-actions"><Link to={`/day/${date(item.recorded_at || item.occurred_at)}`}>{item.status === 'recorded' ? 'View recorded activity' : 'Open Day'}</Link>
      {!history && <button disabled={busy} onClick={() => void dismiss(item.id)}>Dismiss</button>}</div>
    </div></article>)}
    {page?.next_before && <button type="button" disabled={busy || loading} onClick={() => void load(page.next_before)}>Earlier commands</button>}
  </section>
}
