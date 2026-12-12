import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Link } from 'react-router-dom'
import { calendarIsoDateInTimeZone } from '../../lib/time'
import { getActivityRepository, type ActivitySnapshot } from '../activity/activityRepository'
import { actionProgress, appliedLine, clockLabel, deriveProposal, elapsedClock, type ProposalView, type TrackingProposal } from './trackingProposal'
import { activitySource, applyTrackingChange, localTarget } from './trackingChange'
import './proposals.css'

type Status = 'pending' | 'applied' | 'partial' | 'dismissed'
/** How an applied card follows its record: by the journal operation that created it, or the record a stop ended. */
type Follow = { operationId: string | null; source: string | null; id: number | null; stopped: boolean }

function followed(snapshot: ActivitySnapshot | null, follow: Follow | null) {
  if (!snapshot || !follow) return null
  if (follow.operationId) return snapshot.records.find(r => snapshot.provenance?.[r.id] === follow.operationId) ?? null
  return snapshot.records.find(r => activitySource(snapshot, r) === follow.source) ?? snapshot.records.find(r => r.id === follow.id) ?? null
}

/**
 * A Tracking Proposal in the conversation (ADR 0014): live while pending, then Tracked, Stopped, Expired or Dismissed.
 * Confirmation applies the change through the ordinary activity journal, exactly as manual tracking does, so it
 * shares that path's validation, offline queueing, server acknowledgement and switch Undo.
 */
export function TrackingProposalCard({ proposal: p, zone: proposalZone, sourceStatus = 'complete' }: {
  proposal: TrackingProposal
  zone?: string
  sourceStatus?: 'running' | 'complete' | 'stopped' | 'interrupted'
}) {
  const repository = getActivityRepository()
  const activity = useSyncExternalStore(repository.subscribe, repository.getSnapshot)
  const snapshot = activity.snapshot
  const zone = snapshot?.reporting_timezone ?? proposalZone ?? p.zone ?? 'UTC'
  const [now, setNow] = useState(() => repository.now())
  const [chosen, setChosen] = useState<number | null>(null)
  const [status, setStatus] = useState<Status>('pending')
  const [appliedAction, setAppliedAction] = useState<ProposalView['action'] | null>(null)
  const [applying, setApplying] = useState<ProposalView | null>(null)
  const [follow, setFollow] = useState<Follow | null>(null)
  const [error, setError] = useState<string | null>(null)
  const confirming = useRef(false)
  const expired = status === 'pending' && !applying && now >= p.expiresAt
  const pending = status === 'pending' && !expired
  const ready = sourceStatus === 'complete'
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
  const needsType = !view || view.action === 'Start' || view.action === 'Switch' || view.action === 'Record'

  async function confirm() {
    if (!snapshot || !view || view.invalid || !pending || !ready || busy || confirming.current || repository.now() >= p.expiresAt || (needsType && typeId == null)) return
    const running = snapshot.current
    const at = p.at == null ? undefined : new Date(p.at).toISOString()
    confirming.current = true
    setApplying(view); setError(null)
    let operation: string | null = null
    try {
      const onOperation = (id: string) => { operation = id }
      const options = { assistantProposalId: p.id }
      const saved = p.change ? await applyTrackingChange(repository, p, snapshot, view.action, typeId, onOperation)
        : view.action === 'Stop'
          ? await repository.command('stop', undefined, undefined, false, undefined, { at, targetId: running?.id ?? null }, onOperation, options)
          : await repository.command(view.action === 'Start' ? 'start' : 'switch', typeId ?? undefined, p.blockName ?? undefined, false, undefined,
            view.action === 'Start' ? (at ? { at, targetId: null } : undefined) : { at, targetId: running?.id ?? null }, onOperation, options)
      if (!saved) { setError(repository.state.error ?? 'Could not apply this change.'); return }
      if (saved === 'partial') {
        setError(repository.state.error ?? 'Could not save the second interval.')
        setStatus('partial')
        return
      }
      const observed = p.change?.target ? localTarget(snapshot, p.change.target) : running
      setFollow(operation ? { operationId: operation, source: null, id: null, stopped: false }
        : { operationId: null, source: observed ? activitySource(snapshot, observed) : null, id: observed?.id ?? null, stopped: view.action === 'Stop' })
      setAppliedAction(view.action)
      setStatus('applied')
    } finally { confirming.current = false; setApplying(null) }
  }

  const appliedLabel = appliedAction === 'Split' ? 'Split saved' : appliedAction === 'Delete' ? 'Deleted' : appliedAction === 'Edit' ? 'Edited'
    : appliedAction === 'Count toward plan' ? 'Linked' : appliedAction === 'Record' ? 'Recorded' : follow?.stopped ? 'Stopped' : 'Tracked'
  const kicker = status === 'applied' ? appliedLabel : status === 'partial' ? 'Split partly saved' : status === 'dismissed' ? 'Dismissed' : expired ? 'Expired'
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
        {view.invalid ? <><p>{view.invalid}</p>{view.impact.length > 0 && <ul>{view.impact.map(line => <li key={line}>{line}</li>)}</ul>}</>
          : !needsType || typeId != null ? <>
          {(view.action === 'Stop' || view.action === 'Start' || view.action === 'Switch') && <p className="assistant-proposal-when">{p.stop ? `at ${clockLabel(p.at ?? now, zone)}` : p.at == null ? 'from now' : `from ${clockLabel(p.at, zone)} · ${elapsedClock(now - p.at)} so far`}</p>}
          {view.reachesBack && p.at != null ? <p className="assistant-proposal-replace">Recorded time from {clockLabel(p.at, zone)} is replaced by {view.title}.</p> : null}
          <ul>{view.impact.map(line => <li key={line}>{line}</li>)}</ul>
        </> : null}
        {error ? <p role="alert">{error}</p> : null}
        {!ready && <p>{sourceStatus === 'running' ? 'Waiting for the response to finish.' : 'The response did not finish.'}</p>}
        {ready && <footer>
          <button type="button" disabled={busy} onClick={() => setStatus('dismissed')}>Dismiss</button>
          {!view.invalid ? <button type="button" className="assistant-proposal-confirm" disabled={busy || (needsType && typeId == null)} onClick={() => void confirm()}>
            {busy ? actionProgress[view.action] : view.action}</button> : null}
        </footer>}
      </>
      : pending ? <p>Connect once to load Activity Tracking.</p>
      : status === 'applied' ? <>
        <p className="assistant-proposal-when">{appliedAction === 'Delete' ? 'Actual Block removed.' : appliedLine(record, !!follow?.stopped, now, zone)}</p>
        {record ? <Link to={`/day/${calendarIsoDateInTimeZone(record.end_at == null ? new Date(now) : record.start_at, zone)}`}>View in Day →</Link> : null}
      </>
      : status === 'partial' ? <>
        <p role="alert">The first interval was shortened. Check Day before recording the second interval. {error}</p>
        <Link to={`/day/${calendarIsoDateInTimeZone(p.change!.target!.start, zone)}`}>View in Day →</Link>
      </>
      : <p className="assistant-proposal-when">{expired ? 'Expired · not applied' : 'Dismissed · not applied'}</p>}
  </section>
}
