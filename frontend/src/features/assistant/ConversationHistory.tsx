import { useEffect, useRef, useState } from 'react'
import { fetchJson } from '../../lib/api/client'
import { post } from './assistantStream'
import { AssistantCards } from './AssistantCards'
import { readAssistantCard } from './assistantCardData'
import { endpoint, readableError, type ConversationEntry, type HistoryPage, type SavedAttempt } from './useConversationHistory'

export function ConversationHistory({ disabled, onOpen }: { disabled: boolean; onOpen: (id: string, resume?: boolean) => Promise<boolean> }) {
  const [visible, setVisible] = useState(false)
  return <>
    <button type="button" aria-label="Conversation history" disabled={disabled} onClick={() => setVisible(true)}>
      <span aria-hidden className="material-symbols-outlined">history</span> History
    </button>
    {visible && <HistoryDialog onClose={() => setVisible(false)} onOpen={onOpen} />}
  </>
}

function HistoryDialog({ onClose, onOpen }: { onClose: () => void; onOpen: (id: string, resume?: boolean) => Promise<boolean> }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [archived, setArchived] = useState(false)
  const [items, setItems] = useState<ConversationEntry[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [opening, setOpening] = useState(false)
  const [error, setError] = useState('')

  async function load(before: string | null, signal?: AbortSignal, archive = false) {
    setLoading(true); setError('')
    try {
      const page = await fetchJson<HistoryPage>(`${endpoint}?include_ambient=true&archived=${archive}` + (before ? '&before=' + encodeURIComponent(before) : ''), { signal })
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

  async function manage(item: ConversationEntry, action: string) {
    if (action === 'delete' && !window.confirm('Delete this conversation? Unfinished work will stop and pending proposals will be discarded. Saved changes will stay.')) return
    setOpening(true)
    try {
      await fetchJson(`${endpoint}/${item.conversation_id}/control`, post({ action, confirmed: action === 'delete' }))
      await load(null, undefined, archived)
    } catch (error) { setError(readableError(error)) }
    finally { setOpening(false) }
  }

  async function open(id: string, resume: boolean) {
    setOpening(true)
    const opened = await onOpen(id, resume)
    if (opened) onClose()
    else { setError('Could not open this conversation. Please try again.'); setOpening(false) }
  }

  return <dialog ref={dialog} className="assistant-dialog" aria-labelledby="conversation-history-title"
    onCancel={event => { event.preventDefault(); if (!opening) onClose() }}>
    <h2 id="conversation-history-title">Conversation history</h2>
    <button disabled={loading || opening} onClick={() => {
      setArchived(!archived)
      void load(null, undefined, !archived)
    }}>{archived ? 'All conversations' : 'Archived'}</button>
    {loading && <p role="status">Loading conversations…</p>}
    {error && <p role="alert">{error}</p>}
    {!loading && !error && !items.length && <p>No saved conversations yet.</p>}
    {items.length > 0 && <ul className="mt-3 divide-y divide-outline-variant">{items.map(item => <li key={item.conversation_id} className="py-1">
      <button type="button" className="min-h-9 cursor-pointer text-start font-medium hover:underline pointer-coarse:min-h-11"
        disabled={opening} onClick={() => void open(item.conversation_id, item.surface !== 'ambient')}>{item.title}</button>
      {item.active && <small> · Running</small>}{item.attention && <small> · Needs attention</small>}
      <p><time dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleString()}</time></p>
      {item.preview && item.preview !== item.title && <p>{item.preview}</p>}
      <div className="flex gap-4 text-sm text-on-surface-variant">
        {item.surface !== 'ambient' && <button disabled={opening} onClick={() => void manage(item, archived ? 'restore' : 'archive')}>{archived ? 'Restore' : 'Archive'}</button>}
        <button disabled={opening} onClick={() => void manage(item, 'delete')}>Delete</button>
      </div>
    </li>)}</ul>}
    <footer>
      {(next || (error && !items.length)) && <button type="button" disabled={loading || opening} onClick={() => void load(next, undefined, archived)}>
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
    {attempt.steps?.length ? <details><summary>Steps</summary>{attempt.steps.map(step => <p key={step}>{step}</p>)}</details> : null}
    {attempt.status !== 'completed' && <p>{attempt.queued ? "Queued" : statusLabel[attempt.status]}</p>}
    {tracking && <section aria-label="Tracking Proposal">
      <strong>{({ backfill: 'Record past activity', split: 'Split Actual Block', edit: 'Edit Actual Block', delete: 'Delete Actual Block' } as Record<string, string>)[tracking.action] ?? (tracking.action === 'stop' ? 'Stop tracking' : tracking.block_name || 'Track activity')}</strong>
      {tracking.target?.name && <p>{tracking.target.name}</p>}
      {tracking.task_types.length > 0 && <p>{tracking.task_types.map(type => type.path).join(', ')}</p>}
      {(tracking.start || tracking.target?.start_at) && <p>{new Date((tracking.start ?? tracking.target?.start_at)!).toLocaleString()}
        {' '}{(tracking.end ?? tracking.target?.end_at) ? 'to ' + new Date((tracking.end ?? tracking.target?.end_at)!).toLocaleString() : 'to now'}</p>}
      {tracking.at && <p>{new Date(tracking.at).toLocaleString()}</p>}
      <p>{statusLabel[attempt.tracking_proposal_status ?? 'confirmation_unknown']}</p>
    </section>}
    {attempt.tracking_result?.name && <p>Recorded · {attempt.tracking_result.name}</p>}
    {attempt.tracking_result?.message && attempt.answer !== attempt.tracking_result.message && <p>{attempt.tracking_result.message}</p>}

  </>
}

export function SavedReadCards({ cards }: { cards: SavedAttempt['cards'] }) {
  return <AssistantCards cards={cards.map(data => readAssistantCard(data.schema_version === 4 ? 'task_card' : 'plan_card', data))
    .filter(card => card !== null)} />
}
