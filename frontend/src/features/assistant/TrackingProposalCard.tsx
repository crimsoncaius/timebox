import { useEffect, useState, useSyncExternalStore } from 'react'
import { Link } from 'react-router-dom'
import type { ActualBlock } from '../../lib/api'
import { getActivityRepository, type ActivitySnapshot } from '../activity/activityRepository'
import { actionProgress, appliedLine, clockLabel, deriveProposal, elapsedClock, type ProposalView, type TrackingProposal } from './trackingProposal'
import './proposals.css'

type Status = 'pending' | 'applied' | 'dismissed'
/** How an applied card follows its record: by the journal operation that created it, or the record a stop ended. */
type Follow = { operationId: string | null; source: string | null; id: number | null; stopped: boolean }

const sourceOf = (snapshot: ActivitySnapshot, record: ActualBlock) => snapshot.provenance?.[record.id] ?? `baseline:${record.id}`
function followed(snapshot: ActivitySnapshot | null, follow: Follow | null) {
  if (!snapshot || !follow) return null
  if (follow.operationId) return snapshot.records.find(r => snapshot.provenance?.[r.id] === follow.operationId) ?? null
  return snapshot.records.find(r => sourceOf(snapshot, r) === follow.source) ?? snapshot.records.find(r => r.id === follow.id) ?? null
}
const dayOf = (at: number, zone: string) => new Intl.DateTimeFormat('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(at))

/**
 * A Tracking Proposal in the conversation (ADR 0014): live while pending, then Tracked, Stopped, Expired or Dismissed.
 * Confirmation applies the change through the ordinary activity journal, exactly as manual tracking does, so it
 * shares that path's validation, offline queueing, server acknowledgement and switch Undo.
 */
export function TrackingProposalCard({ proposal: p, zone: proposalZone }: { proposal: TrackingProposal; zone?: string }) {
  const repository = getActivityRepository()
  const activity = useSyncExternalStore(repository.subscribe, repository.getSnapshot)
  const snapshot = activity.snapshot
  const zone = snapshot?.reporting_timezone ?? proposalZone ?? 'UTC'
  const [now, setNow] = useState(() => repository.now())
  const [chosen, setChosen] = useState<number | null>(null)
  const [status, setStatus] = useState<Status>('pending')
  const [applying, setApplying] = useState<ProposalView | null>(null)
  const [follow, setFollow] = useState<Follow | null>(null)
  const [error, setError] = useState<string | null>(null)
  const expired = status === 'pending' && !applying && now >= p.expiresAt
  const pending = status === 'pending' && !expired
  const record = status === 'applied' ? followed(snapshot, follow) : null
  const live = pending || (record != null && record.end_at == null && !follow?.stopped)

  useEffect(() => {
    if (!live) return
    // Cards are live: elapsed time ticks and the impact follows tracking changes made elsewhere.
    const tick = window.setInterval(() => setNow(repository.now()), 1000)
    const poll = pending ? window.setInterval(() => { void repository.refresh() }, 15000) : undefined
    return () => { window.clearInterval(tick); if (poll) window.clearInterval(poll) }
  }, [live, pending, repository])
  useEffect(() => { if (!snapshot) void repository.refresh() }, [snapshot, repository])
  // Undo means the change never happened: the card may be confirmed again until it expires.
  useEffect(() => repository.subscribeUndone(operation => {
    if (follow?.operationId === operation) { setStatus('pending'); setFollow(null) }
  }), [repository, follow])

  const view = applying ?? (snapshot ? deriveProposal(p, chosen, snapshot, now, zone) : null)
  const valid = pending && view != null && view.invalid == null
  const single = p.taskTypes.length === 1 ? p.taskTypes[0].id : null
  const typeId = chosen ?? single
  const busy = applying != null || activity.busy

  async function confirm() {
    if (!snapshot || !view || view.invalid || status !== 'pending' || applying) return
    const running = snapshot.current
    const at = p.at == null ? undefined : new Date(p.at).toISOString()
    setApplying(view); setError(null)
    let operation: string | null = null
    try {
      const saved = view.action === 'Stop'
        ? await repository.command('stop', undefined, undefined, false, undefined, { at, targetId: running?.id ?? null }, id => { operation = id })
        : await repository.command(view.action === 'Start' ? 'start' : 'switch', typeId ?? undefined, p.blockName ?? undefined, false, undefined,
          view.action === 'Start' ? (at ? { at, targetId: null } : undefined) : { at, targetId: running?.id ?? null }, id => { operation = id })
      if (!saved) { setError(repository.state.error ?? 'Could not apply this change.'); return }
      setFollow(view.action === 'Stop'
        ? { operationId: null, source: running ? sourceOf(snapshot, running) : null, id: running?.id ?? null, stopped: true }
        : { operationId: operation, source: null, id: null, stopped: false })
      setStatus('applied')
    } finally { setApplying(null) }
  }

  const kicker = status === 'applied' ? (follow?.stopped ? 'Stopped' : 'Tracked') : status === 'dismissed' ? 'Dismissed' : expired ? 'Expired'
    : !view ? 'Tracking' : view.invalid ? `Can't ${view.action.toLowerCase()}` : view.action
  const title = view?.title ?? (p.stop ? 'Stop tracking' : p.taskTypes.length === 1 ? p.taskTypes[0].path : 'Choose an activity')
  const left = p.expiresAt - now
  return <section className={`assistant-proposal${valid || live ? ' is-live' : ''}`} aria-label="Tracking proposal">
    <header><span aria-hidden className="assistant-proposal-dot" /><h3>{kicker}</h3>
      {valid && !applying && left <= 5 * 60000 ? <small>Expires in {Math.floor(left / 60000) + 1} min</small> : null}</header>
    <p className="assistant-proposal-title">{pending ? title : (chosen != null ? p.taskTypes.find(t => t.id === chosen)?.path : null) ?? title}</p>
    {pending && applying ? <p role="status">{actionProgress[applying.action]}</p>
      : pending && view && snapshot ? <>
        {p.taskTypes.length > 1 ? <div className="assistant-proposal-choices" role="group" aria-label="Choose an activity">{p.taskTypes.map(option =>
          <button key={option.id} type="button" aria-pressed={typeId === option.id} disabled={busy} onClick={() => setChosen(option.id)}>{option.path}</button>)}</div> : null}
        {view.invalid ? <p>{view.invalid}</p> : typeId != null || p.stop ? <>
          <p className="assistant-proposal-when">{p.stop ? `at ${clockLabel(p.at ?? now, zone)}` : p.at == null ? 'from now' : `from ${clockLabel(p.at, zone)} · ${elapsedClock(now - p.at)} so far`}</p>
          {view.reachesBack && p.at != null ? <p className="assistant-proposal-replace">Recorded time from {clockLabel(p.at, zone)} is replaced by {view.title}.</p> : null}
          <ul>{view.impact.map(line => <li key={line}>{line}</li>)}</ul>
        </> : null}
        {error ? <p role="alert">{error}</p> : null}
        <footer>
          <button type="button" disabled={busy} onClick={() => setStatus('dismissed')}>Dismiss</button>
          {!view.invalid ? <button type="button" className="assistant-proposal-confirm" disabled={busy || (!p.stop && typeId == null)} onClick={() => void confirm()}>
            {busy ? actionProgress[view.action] : view.action}</button> : null}
        </footer>
      </>
      : pending ? <p>Connect once to load Activity Tracking.</p>
      : status === 'applied' ? <>
        <p className="assistant-proposal-when">{appliedLine(record, !!follow?.stopped, now, zone)}</p>
        {record ? <Link to={`/day/${dayOf(record.end_at == null ? now : Date.parse(record.start_at), zone)}`}>View in Day →</Link> : null}
      </>
      : <p className="assistant-proposal-when">{expired ? 'Expired · not applied' : 'Dismissed · not applied'}</p>}
  </section>
}
