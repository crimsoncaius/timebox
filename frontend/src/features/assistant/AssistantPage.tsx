import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Layout } from '../../components/Layout'
import { ContextualHelp } from '../../components/ContextualHelp'
import { fetchJson, fetchVoid, protocolHeaders } from '../../lib/api/client'
import './assistant.css'
import { QuickFailures } from './QuickFailures'
import { ConversationHistory, SavedProposalStates, SavedReadCards } from './ConversationHistory'
import { useConversationHistory, type Exchange } from './useConversationHistory'
import { getActivityRepository } from '../activity/activityRepository'
import { TrackingProposalCard } from './TrackingProposalCard'
import { parseTrackingProposal, type TrackingProposal } from './trackingProposal'
import { TaskProposalCard } from './TaskProposalCard'
import { TaskProposalStore } from './taskProposals'
import { ReviewCorrectionDialog } from './ReviewCorrectionDialog'
import type { ReviewRow } from './reviewRows'
import { ReviewDetailsDialog } from './ReviewDetailsDialog'

type Review = ReviewRow
type Page = { items: Review[]; next_before: number | null; unchecked_count: number; timezone: string; task_types: { id: number; name: string }[] }
const post = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) })
const message = (error: unknown) => error instanceof Error ? error.message : 'Could not connect. Please try again.'

export function AssistantPage() {
  const [tab, setTab] = useState<'conversation' | 'review'>('conversation')
  return <Layout><section className="assistant-page">
    <header><h1>Assistant</h1></header>
    <nav aria-label="Assistant sections" className="assistant-tabs">
      <button aria-current={tab === 'conversation' ? 'page' : undefined} onClick={() => setTab('conversation')}>Conversation</button>
      <button aria-current={tab === 'review' ? 'page' : undefined} onClick={() => setTab('review')}>Review</button>
    </nav>
    <div hidden={tab !== 'conversation'}><Conversation /></div>
    {tab === 'review' && <Reviews />}
  </section></Layout>
}

function Conversation() {
  const [draft, setDraft] = useState('')
  const [exchanges, setExchanges] = useState<Exchange[]>([])
  const [busy, setBusy] = useState(false)
  const restore = useCallback((exchanges: Exchange[]) => { setExchanges(exchanges); setDraft('') }, [])
  const history = useConversationHistory(restore)
  const { current: conversation, previous } = history
  const composerBlocked = busy || history.loading || history.closed || history.running || history.restoreFailed
  const abort = useRef<AbortController | null>(null)
  const tasks = useRef(new TaskProposalStore()).current
  useEffect(() => () => abort.current?.abort(), [])
  function update(run: string, change: Partial<Exchange> | ((e: Exchange) => Partial<Exchange>)) {
    setExchanges(all => all.map(e => e.run === run ? { ...e, ...(typeof change === 'function' ? change(e) : change) } : e))
  }
  async function send() {
    if (composerBlocked || !draft.trim()) return
    const run = crypto.randomUUID(), question = draft.trim()
    setBusy(true); setDraft(''); setExchanges(all => [...all, { run, question, answer: '' }])
    try {
      if (!conversation.current) history.remember((await fetchJson<{ conversation_id: string }>('/assistant/conversations', post({ capabilities: ['tracking_proposal_v1'] }))).conversation_id)
      for (const received of previous.current) {
        await fetchVoid(`/assistant/conversations/${conversation.current}/runs/${received}/ack`, post({}))
        previous.current = previous.current.slice(1)
      }
      tasks.beforeSend()
      const controller = new AbortController(); abort.current = controller
      const response = await fetch(`${import.meta.env.VITE_API_BASE_URL || '/api'}/assistant/conversations/${conversation.current}/messages`, {
        ...post({ run_id: run, message: question, tracking_mode: 'confirm' }), signal: AbortSignal.any([controller.signal, AbortSignal.timeout(135000)]), headers: { 'Content-Type': 'application/json', ...protocolHeaders() },
      })
      if (!response.ok) { const error = await response.json(); throw new Error(typeof error.detail === 'string' ? error.detail : 'Could not start Assistant.') }
      const reader = response.body!.getReader(), decoder = new TextDecoder()
      let buffer = '', completed = false, sequence = 0
      while (true) {
        const { done, value } = await reader.read(); if (done) break
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
        let boundary: number
        while ((boundary = buffer.indexOf('\n\n')) >= 0) {
          const frame = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2)
          const kind = frame.split('\n').find(l => l.startsWith('event:'))?.slice(6).trim()
          const raw = frame.split('\n').filter(l => l.startsWith('data:')).map(l => l.slice(5).trimStart()).join('\n')
          if (!raw) continue
          const data = JSON.parse(raw)
          if (data.run_id !== run || data.sequence !== ++sequence) throw new Error('Response interrupted. Please send a new message.')
          if (kind === 'text_delta') update(run, e => ({ answer: e.answer + data.text }))
          if (kind === 'plan_card' || kind === 'task_card') update(run, e => ({ cards: [...(e.cards ?? []), data] }))
          if (kind === 'tracking_proposal') update(run, { tracking: parseTrackingProposal(data) })
          if (kind === 'task_proposal') update(run, { taskOperation: tasks.add(data, conversation.current!, run).operation_id })
          if (kind === 'failed' || kind === 'stopped') throw new Error(data.message || 'Response stopped. Please send a new message.')
          if (kind === 'completed') completed = true
        }
      }
      if (!completed) throw new Error('Connection lost. Please send a new message.')
      previous.current = [run]
      tasks.complete(run)
    } catch (error) { tasks.fail(run); update(run, { error: message(error) }) }
    finally { setBusy(false); abort.current = null }
  }
  return <div className="assistant-conversation">
    <div className="assistant-row-actions">
      <ConversationHistory disabled={busy || history.loading} onOpen={history.open} />
      <button type="button" disabled={busy || history.loading || !conversation.current} onClick={() => void history.startNew()}>New conversation</button>
      {(history.closed || history.running || history.restoreFailed) && conversation.current &&
        <button type="button" disabled={history.loading} onClick={() => void history.open(conversation.current!, history.closed)}>
          {history.closed ? 'Resume conversation' : 'Refresh conversation'}
        </button>}
    </div>
    {history.loading && <p role="status">Loading conversation…</p>}
    {history.error && <p role="alert">{history.error}</p>}
    {!history.loading && exchanges.length === 0 && <div className="assistant-intro"><h2>What’s on your mind?</h2><p>Ask about your day, your tasks, or your tracked time.</p></div>}
    <div aria-live="polite">{exchanges.map(e => <article className="assistant-exchange" key={e.run}>
      <p className="assistant-question">{e.question}</p>
      {e.saved && <SavedProposalStates attempt={e.saved} />}
      {e.cards?.length ? <SavedReadCards cards={e.cards} /> : null}
      <p className="assistant-answer">{e.answer}</p>
      {e.tracking && <TrackingProposalCard proposal={e.tracking} />}
      {e.taskOperation && <TaskProposalCard store={tasks} operationId={e.taskOperation} conversationBusy={busy} />}
      {e.error && <p role="alert">{e.error}</p>}
    </article>)}</div>
    <form onSubmit={e => { e.preventDefault(); void send() }} className="assistant-composer">
      <label htmlFor="tracking-command">Message Assistant</label>
      <div><input id="tracking-command" maxLength={4000} value={draft} onChange={e => setDraft(e.target.value)} placeholder="What’s on your mind?" /><button disabled={composerBlocked || !draft.trim()} type="submit">{busy ? 'Thinking…' : 'Send →'}</button></div>
    </form>
  </div>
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
      setPage(data); setRows(data.items); setSelected(new Set())
    } catch (e) { if (id === requestId.current) setError(message(e)) }
    finally { if (id === requestId.current) setBusy(false) }
  }, [])
  useEffect(() => { void load() }, [load])
  const zone = page?.timezone || 'UTC'
  const time = (value: string | null) => value ? new Intl.DateTimeFormat(undefined, { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) : 'Still running'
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
    {!reviewed && rows.length > 0 && <div className="assistant-selection"><label><input type="checkbox" disabled={busy} checked={selected.size === rows.length} onChange={e => setSelected(e.target.checked ? new Set(rows.map(r => r.id)) : new Set())} /> Select loaded</label><button disabled={busy || !selected.size} onClick={() => void acknowledge()}>Mark reviewed ({selected.size})</button></div>}
    <QuickFailures key={String(reviewed)} history={reviewed} timezone={zone} />
    {!busy && !error && rows.length === 0 && <div className="assistant-empty"><h3>{reviewed ? 'No reviewed activity yet' : 'No recorded activities to review'}</h3><p>Recorded activities appear here separately from failed commands.</p></div>}
    {rows.map(row => { const record = row.record || row.receipt.record; return <article key={row.id} className="assistant-review-row">
      {!reviewed && <input aria-label={`Select ${row.receipt.question}`} type="checkbox" disabled={busy} checked={selected.has(row.id)} onChange={e => setSelected(old => { const next = new Set(old); if (e.target.checked) next.add(row.id); else next.delete(row.id); return next })} />}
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
