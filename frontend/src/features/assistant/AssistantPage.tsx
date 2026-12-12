import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Layout } from '../../components/Layout'
import { ContextualHelp } from '../../components/ContextualHelp'
import { fetchJson } from '../../lib/api/client'
import './assistant.css'
import { QuickFailures } from './QuickFailures'
import { AssistantConversation } from './AssistantTranscript'
import { ReviewCorrectionDialog } from './ReviewCorrectionDialog'
import type { ReviewRow } from './reviewRows'
import { ReviewDetailsDialog } from './ReviewDetailsDialog'

type Review = ReviewRow
type Page = { items: Review[]; next_before: number | null; unchecked_count: number; timezone: string; task_types: { id: number; name: string }[] }
const post = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) })
const message = (error: unknown) => error instanceof Error ? error.message : 'Could not connect. Please try again.'

export function AssistantPage({ conversation }: { conversation?: ReactNode } = {}) {
  const [params, setParams] = useSearchParams()
  const tab = params.get('view') === 'review' ? 'review' : 'conversation'
  function select(review: boolean) {
    const next = new URLSearchParams(params)
    if (review) next.set('view', 'review')
    else next.delete('view')
    setParams(next)
  }
  return <Layout><section className="assistant-page">
    <header><h1>Assistant</h1></header>
    <nav aria-label="Assistant sections" className="assistant-tabs">
      <button aria-current={tab === 'conversation' ? 'page' : undefined} onClick={() => select(false)}>Conversation</button>
      <button aria-current={tab === 'review' ? 'page' : undefined} onClick={() => select(true)}>Review</button>
    </nav>
    <div hidden={tab !== 'conversation'}>{conversation ?? <AssistantConversation getScreen={() => ({ page: 'assistant' })} />}</div>
    {tab === 'review' && <Reviews />}
  </section></Layout>
}

function Reviews() {
  const [page, setPage] = useState<Page | null>(null), [rows, setRows] = useState<Review[]>([])
  const [reviewed, setReviewed] = useState(false), [selected, setSelected] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState(false), [error, setError] = useState(''), [edit, setEdit] = useState<Review | null>(null), [details, setDetails] = useState<Review | null>(null)
  const requestId = useRef(0)
  const load = useCallback(async (more = false, history = false, before: number | null = null) => {
    const id = ++requestId.current
    setBusy(true); setError('')
    try {
      const data = await fetchJson<Page>(`/assistant/reviews?reviewed=${history}${more && before ? `&before=${before}` : ''}`)
      if (id !== requestId.current) return
      setPage(data)
      setRows(current => {
        const merged = new Map((more ? current : []).map(row => [row.id, row]))
        for (const row of data.items) if (!merged.has(row.id)) merged.set(row.id, row)
        return [...merged.values()]
      })
      if (!more) setSelected(new Set())
    } catch (e) { if (id === requestId.current) setError(message(e)) }
    finally { if (id === requestId.current) setBusy(false) }
  }, [])
  useEffect(() => { void load() }, [load])
  const zone = page?.timezone || 'UTC'
  const time = (value: string | null) => value ? new Intl.DateTimeFormat(undefined, { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) : 'Still running'
  const selectableIds = rows.slice(0, 50).map(row => row.id)
  const allSelected = selectableIds.length > 0 && selectableIds.every(id => selected.has(id))
  async function acknowledge() {
    setBusy(true); setError('')
    try { await fetchJson('/assistant/reviews/acknowledge', post({ items: rows.filter(r => selected.has(r.id)).map(({ id, revision }) => ({ id, revision })) })); await load(false, reviewed) }
    catch (e) { setError(message(e)); setBusy(false) }
  }
  return <section>
    <div className="assistant-review-heading"><div><div className="flex items-center gap-2"><h2>A moment to look back</h2><ContextualHelp title="Review activity">Correct anything that doesn’t look right.</ContextualHelp></div><p>Check recorded activities and commands that need attention.</p></div><button disabled={busy} onClick={() => void load(false, reviewed)}>Refresh</button></div>
    <div className="assistant-review-toolbar"><div className="assistant-filters">{[false, true].map(history => <button key={String(history)} aria-pressed={reviewed === history} disabled={busy} onClick={() => { setReviewed(history); setRows([]); void load(false, history) }}>{history ? 'History' : 'Needs attention'}</button>)}</div><span>Times in {zone}</span></div>
    {error && <p role="alert" className="assistant-error">{error}</p>}
    {busy && <p role="status">Loading…</p>}
    {!reviewed && rows.length > 0 && <div className="assistant-selection"><label><input type="checkbox" disabled={busy} checked={allSelected} onChange={e => setSelected(e.target.checked ? new Set(selectableIds) : new Set())} /> {rows.length > 50 ? 'Select first 50' : 'Select loaded'}</label><button disabled={busy || !selected.size} onClick={() => void acknowledge()}>Mark reviewed ({selected.size})</button></div>}
    <QuickFailures key={String(reviewed)} history={reviewed} timezone={zone} />
    {!busy && !error && rows.length === 0 && <div className="assistant-empty"><h3>{reviewed ? 'No reviewed activity yet' : 'No recorded activities to review'}</h3><p>Recorded activities appear here separately from failed commands.</p></div>}
    {rows.map(row => { const record = row.record || row.receipt.record; return <article key={row.id} className="assistant-review-row">
      {!reviewed && <input aria-label={`Select ${row.receipt.question}`} type="checkbox" disabled={busy || (selected.size >= 50 && !selected.has(row.id))} checked={selected.has(row.id)} onChange={e => setSelected(old => { const next = new Set(old); if (e.target.checked) next.add(row.id); else next.delete(row.id); return next })} />}
      <div><blockquote>“{row.receipt.question}”</blockquote><h3><span>{row.receipt.action}</span> {record.name || record.task_type.name}</h3><p>{record.task_type.name} · {time(record.start_at)} → {time(record.end_at)}</p>
      {!row.record && <p>This activity was removed or split. Inspect it in Day.</p>}{row.changed_since_review && <p>Changed since you reviewed it.</p>}
      <details><summary>Originally recorded</summary><p>{row.receipt.record.name || row.receipt.record.task_type.name} · {time(row.receipt.record.start_at)} → {row.receipt.record.end_at ? time(row.receipt.record.end_at) : 'Running when recorded'}</p></details>
      <div className="assistant-row-actions"><button onClick={() => setDetails(row)}>Details</button><button disabled={!row.record || busy} onClick={() => setEdit(row)}>Correct</button><Link to={`/day/${new Intl.DateTimeFormat('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(record.start_at))}`}>Open day →</Link></div></div>
    </article> })}
    {page?.next_before && <button disabled={busy} onClick={() => void load(true, reviewed, page.next_before)}>Earlier activity</button>}
    {details && <ReviewDetailsDialog key={details.id} row={details} zone={zone} canAdjust={!busy} onClose={() => setDetails(null)} onAdjust={() => { setDetails(null); setEdit(details) }} />}
    {edit && page && <ReviewCorrectionDialog key={edit.id} row={edit} types={page.task_types} timezone={zone} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); void load(false, reviewed) }} />}
  </section>
}
