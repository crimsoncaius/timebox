import { useEffect, useRef, useState } from 'react'
import { fetchJson } from '../../lib/api/client'
import { endpoint, readableError, type ConversationEntry, type HistoryPage, type SavedAttempt, type SavedCard } from './useConversationHistory'

export function ConversationHistory({ disabled, onOpen }: { disabled: boolean; onOpen: (id: string) => Promise<boolean> }) {
  const [visible, setVisible] = useState(false)
  return <>
    <button type="button" disabled={disabled} onClick={() => setVisible(true)}>Conversation history</button>
    {visible && <HistoryDialog onClose={() => setVisible(false)} onOpen={onOpen} />}
  </>
}

function HistoryDialog({ onClose, onOpen }: { onClose: () => void; onOpen: (id: string) => Promise<boolean> }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [items, setItems] = useState<ConversationEntry[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [opening, setOpening] = useState(false)
  const [error, setError] = useState('')

  async function load(before: string | null, signal?: AbortSignal) {
    setLoading(true); setError('')
    try {
      const page = await fetchJson<HistoryPage>(before ? `${endpoint}?before=${encodeURIComponent(before)}` : endpoint, { signal })
      if (signal?.aborted) return
      setItems(items => before ? [...items, ...page.items] : page.items)
      setNext(page.next_before)
    } catch (error) { if (!signal?.aborted) setError(readableError(error)) }
    finally { if (!signal?.aborted) setLoading(false) }
  }

  useEffect(() => {
    dialog.current?.showModal()
    const request = new AbortController()
    void load(null, request.signal)
    return () => request.abort()
  }, [])

  async function open(id: string) {
    setOpening(true)
    const opened = await onOpen(id)
    if (opened) onClose()
    else { setError('Could not open this conversation. Please try again.'); setOpening(false) }
  }

  return <dialog ref={dialog} className="assistant-dialog" aria-labelledby="conversation-history-title"
    onCancel={event => { event.preventDefault(); if (!opening) onClose() }}>
    <h2 id="conversation-history-title">Conversation history</h2>
    {loading && <p role="status">Loading conversations…</p>}
    {error && <p role="alert">{error}</p>}
    {!loading && !error && !items.length && <p>No saved conversations yet.</p>}
    {items.length > 0 && <ul>{items.map(item => <li key={item.conversation_id}>
      <button type="button" disabled={opening} onClick={() => void open(item.conversation_id)}>{item.title}</button>
      <p><time dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleString()}</time></p>
      {item.preview && item.preview !== item.title && <p>{item.preview}</p>}
    </li>)}</ul>}
    <footer>
      {(next || (error && !items.length)) && <button type="button" disabled={loading || opening} onClick={() => void load(next)}>
        {next ? 'Earlier conversations' : 'Retry'}
      </button>}
      <button type="button" disabled={opening} onClick={onClose}>Close</button>
    </footer>
  </dialog>
}

const statusLabel: Record<string, string> = {
  draft: 'Draft', running: 'Response in progress', interrupted: 'Interrupted', stopped: 'Stopped',
  pending: 'Pending', suspended: 'Suspended', applied: 'Applied', expired: 'Expired', cancelled: 'Cancelled',
  stale: 'Needs a fresh review', replaced: 'Replaced', invalid: 'Incomplete', undone: 'Undone',
  recorded: 'Recorded', not_recorded: 'Activity was not recorded', incomplete: 'Incomplete',
  confirmation_unknown: 'Confirmation status unavailable',
}

export function SavedProposalStates({ attempt }: { attempt: SavedAttempt }) {
  const tracking = attempt.tracking_proposal
  return <>
    {attempt.status !== 'completed' && <p>{statusLabel[attempt.status]}</p>}
    {tracking && <section aria-label="Tracking Proposal">
      <strong>{tracking.action === 'stop' ? 'Stop tracking' : tracking.block_name || 'Track activity'}</strong>
      {tracking.task_types.length > 0 && <p>{tracking.task_types.map(type => type.path).join(', ')}</p>}
      {tracking.at && <p>{new Date(tracking.at).toLocaleString()}</p>}
      <p>{statusLabel[attempt.tracking_proposal_status ?? 'confirmation_unknown']}</p>
    </section>}
    {attempt.tracking_result?.name && <p>Recorded · {attempt.tracking_result.name}</p>}
    {attempt.tracking_result?.message && <p>{attempt.tracking_result.message}</p>}
    {attempt.task_proposals.map(({ review, result }) => <section key={review.proposal_id} aria-label="Task changes">
      <strong>Task changes · {statusLabel[result.undo_result?.status === 'applied' ? 'undone' : review.status] ?? review.status}</strong>
      <ul>{review.review_targets.map((target, index) => <li key={index}>{target.after?.title ?? target.before?.title ?? 'Task'}</li>)}</ul>
      {review.status === 'pending' && <p>Open this conversation in the Android Assistant to review and confirm.</p>}
    </section>)}
  </>
}

export function SavedReadCards({ cards }: { cards: SavedCard[] }) {
  return cards.map(card => {
    const formatTime = (at: string) => new Date(at).toLocaleTimeString([], { timeZone: card.reporting_timezone, hour: '2-digit', minute: '2-digit' })
    const minuteTime = (minute: number) => `${Math.floor(minute / 60)}:${String(minute % 60).padStart(2, '0')}`
    const title = card.schema_version === 4 ? 'Tasks' : card.schema_version === 3 ? 'Time by Task Type' : 'Scheduled and recorded activity'
    const date = card.date ?? (card.start ? `${card.start} to ${card.end}` : null)
    return <details open className="assistant-exchange" key={card.snapshot_id}>
      <summary>{date ? `${title} · ${date}` : title}</summary>
      <p>Read at {new Date(card.read_at).toLocaleString([], { timeZone: card.reporting_timezone })} · {card.reporting_timezone}</p>
      <ul>
        {card.planned_blocks?.map((row, index) => <li key={index}>{row.name || row.task_title || row.task_type} · {minuteTime(row.start_minute)} to {minuteTime(row.end_minute)}</li>)}
        {card.blocks?.map(row => <li key={`${row.lane}-${row.id}`}>{row.name || row.task_title || row.task_type} · {row.lane} · {formatTime(row.start_at)} to {formatTime(row.end_at)}</li>)}
        {card.types?.map(row => <li key={`${row.task_type}-${row.period}`}>{row.task_type} · {row.period}
          {row.planned_seconds != null && ` · ${Math.round(row.planned_seconds / 60)} min planned`}
          {row.actual_seconds != null && ` · ${Math.round(row.actual_seconds / 60)} min recorded`}
        </li>)}
        {card.rows?.map(row => <li key={row.id}>{row.title} · {row.lifecycle}</li>)}
      </ul>
      {card.recurring_not_materialized && <p>Future recurring work has yet to be added.</p>}
      {card.actual_unavailable_reason && <p>{card.actual_unavailable_reason}</p>}
      {!(card.planned_blocks?.length || card.blocks?.length || card.types?.length || card.rows?.length) && <p>No results in this saved read.</p>}
    </details>
  })
}
