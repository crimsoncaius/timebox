import { Link } from 'react-router-dom'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { creationOnly, taskApi, type TaskOperationResult, type TaskProposal, type TaskProposalEntry, type TaskProposalStore, type TaskReceipt, type TaskReviewTarget } from './taskProposals'
import { formatInstant, isGenericUndo, taskConfirmationLabel, taskDisplayValue, taskFieldLabel, taskKindLabel, taskReviewAction, taskStatusLabel } from './taskPresentation'
import { createTaskSubmissions, TaskProposalRejected } from './taskSubmissions'
import './proposals.css'

const hidden = new Set(['completion_precision', 'completion_local_date', 'completion_timezone'])
function ReviewTarget({ proposal, target, descriptions }: { proposal: TaskProposal; target: TaskReviewTarget; descriptions: TaskProposal | null }) {
  const zone = proposal.request_anchor.reporting_timezone
  const fields = [...new Set([...Object.keys(target.before ?? {}), ...Object.keys(target.after)])].filter(f => !hidden.has(f) && !(target.before == null && f === 'title'))
  const key = target.kind === 'series' ? 'series:' + target.target.series_id : String(target.target.id ?? target.target.ref)
  const effects = proposal.side_effects[key]
  const full = descriptions?.review_targets.find(t => JSON.stringify(t.target) === JSON.stringify(target.target))
  return <div className="assistant-task-target">
    <p className="assistant-proposal-title">{target.title}</p>
    <p><small>{taskReviewAction(target)}{target.kind !== 'ordinary' ? ' · ' + taskKindLabel[target.kind] : ''}</small></p>
    {target.kind === 'subtask' && target.parent != null && <p>Parent Task {taskDisplayValue(target.parent, '', zone)}</p>}
    {fields.length ? <dl>{fields.map(field => {
      if (field === 'description') return <div key={field} className="contents">
        <dt>Description</dt>
        <dd>{full ? <>
          {full.before && <p>Current description {typeof full.before.description === 'object' && full.before.description != null
            ? <>{(full.before.description as { characters: number }).characters} characters.{' '}
              {full.target.id != null && <Link to={'/battle-plan?task=' + full.target.id}>Open Task Detail</Link>}</>
            : <span className="assistant-task-description">{'\n'}{String(full.before.description ?? '') || '(Empty)'}</span>}</p>}
          <p>Proposed description<span className="assistant-task-description">{'\n'}{String(full.after.description ?? '') || '(Empty)'}</span></p>
        </> : 'Changed · separate review'}</dd>
      </div>
      const before = target.before && field in target.before ? taskDisplayValue(target.before[field], field, zone, proposal.references) : null
      const after = field in target.after ? taskDisplayValue(target.after[field], field, zone, proposal.references) : null
      return <div key={field} className="contents"><dt>{taskFieldLabel(field)}</dt><dd>{before != null && after != null ? `${before} → ${after}` : after ?? before ?? 'None'}</dd></div>
    })}</dl> : null}
    {target.transitions.map(transition => {
      const detail = transitionDetails[transition]
      return detail && <p key={transition}><small>{detail}</small></p>
    })}
    {effects ? <div aria-label="Also changes"><h4>Also changes</h4><ul>
      {effects.tracking ? <li>{effects.tracking === 'stop' ? 'Stops the linked running Actual Block.' : 'Tracking stays unchanged.'}</li> : null}
      {Array.isArray(effects.removed_plans) ? <li>{effects.removed_plans.length} Planned Blocks removed</li> : null}
      {Array.isArray(effects.detached_actual_ids) && effects.detached_actual_ids.length ? <li>Detach plan links from Actual Blocks: {effects.detached_actual_ids.map(id => `#${id}`).join(', ')}</li> : null}
      {Array.isArray(effects.cleared_fields) ? <li>Clears: {effects.cleared_fields.map(f => taskFieldLabel(String(f))).join(', ')}</li> : null}
      {Array.isArray(effects.affected_subtask_ids) && <li>{effects.affected_subtask_ids.length} Subtasks affected</li>}
      {effects.quota_progress != null && <li>{quotaProgress(effects.quota_progress)}</li>}
      <SeriesEffects effects={effects} />
    </ul></div> : null}
  </div>
}

const transitionDetails: Record<string, string> = {
  complete_now: 'Records completion now. Review the effects on linked tracking and future Planned Blocks below.',
  complete_at: 'Records earlier completion.',
  reopen_task: 'Reopens the Task and clears its recorded completion.',
  delete_task: 'Permanently removes the Task and its Subtasks from Trash.',
}

function quotaProgress(value: unknown) {
  const { before, after, required } = value as { before: number; after: number; required: number }
  return 'Quota Tracker: ' + before + ' to ' + after + ' of ' + required + ' sessions'
}

function SeriesEffects({ effects }: { effects: Record<string, unknown> }) {
  return <>
    {Array.isArray(effects.removed_occurrences) && effects.removed_occurrences.map(row =>
      <li key={row.task_id}>Removes saved work on {row.date} for {row.title}</li>)}
    {Array.isArray(effects.unlinked_checklist_items) && effects.unlinked_checklist_items.map(row =>
      <li key={row.id}>Removes {row.title} from the series. {row.linked_subtask_count} historical Subtasks lose their Checklist Item link.</li>)}
    {Array.isArray(effects.rebuild_checklist_occurrences) && effects.rebuild_checklist_occurrences.map(row =>
      <li key={row.task_id}>Updates Checklist Items for {row.title} on {row.date}</li>)}
  </>
}

function changeLabel(receipt: TaskReceipt, change: NonNullable<TaskReceipt['changes']>[number]) {
  const values = change.approved_after_values
  if (Object.values(receipt.created ?? {}).includes(change.target_id)) return change.kind === 'subtask' ? 'Subtask created' : 'Task created'
  if (values.state === 'trash') return change.kind === 'subtask' ? 'Subtask moved to Trash' : 'Task moved to Trash'
  if (values.state === 'deleted') return 'Task permanently deleted'
  if (values.state === 'archived') return 'Task archived'
  if (values.state === 'active') return 'Task returned to active work'
  if (change.kind === 'series') return values.status === 'paused' ? 'Recurring Task Series paused'
    : values.status === 'ended' ? 'Recurring Task Series ended' : 'Recurring Task Series updated'
  if (values.status === 'completed' || 'completion' in values) return 'Task completed'
  if (values.status === 'incomplete' || (values.completed_at === null && 'completion_precision' in values)) return 'Task reopened'
  return change.kind === 'subtask' ? 'Subtask updated' : 'Task updated'
}

/** Receipt values are authoritative; no live task lookup and no private description text. */
export function TaskResult({ result, proposal, onUndo, busy }: { result: TaskOperationResult; proposal?: TaskProposal; onUndo?: () => void; busy?: boolean }) {
  const receipt = result.receipt
  const zone = proposal?.request_anchor.reporting_timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone
  if (!receipt) return <section className="assistant-proposal" aria-label="Task change result">
    <header><h4>Task change result</h4></header>
    <p role="status">{taskStatusLabel(result.status, result)}</p>
    {result.submission?.reason ? <p><small>{taskFieldLabel(result.submission.reason)}</small></p> : null}
  </section>
  const changes = receipt.changes ?? []
  const genericUndo = proposal ? !(proposal.operations.length === 1 && proposal.operations[0].op === 'complete_now') : isGenericUndo(result)
  const target = (id: number) => proposal?.review_targets.find(t => (t.target.series_id ?? t.target.id ?? (t.target.ref ? receipt.created?.[t.target.ref] : undefined)) === id)
  return <section className="assistant-proposal" aria-label="Task change result">
    <header><h4>{changes.length > 1 ? `${changes.length} changes saved together` : 'Saved'}</h4></header>
    {changes.map(change => {
      const values = change.approved_after_values
      const created = Object.values(receipt.created ?? {}).includes(change.target_id)
      const showStatus = values.status === 'in_progress' || (values.status === 'open' && !created && !('completed_at' in values))
      const shown = Object.entries(values).filter(([f]) => f !== 'title' && !hidden.has(f) && (f !== 'status' || showStatus))
      return <div key={change.kind + ':' + change.target_id}>
        <p className="assistant-proposal-title">{String(values.title ?? target(change.target_id)?.title ?? `${taskKindLabel[change.kind]} #${change.target_id}`)}</p>
        <p role="status"><small>{changeLabel(receipt, change)}</small></p>
        {shown.length ? <dl>{shown.map(([field, value]) => <div key={field} className="contents"><dt>{taskFieldLabel(field)}</dt>
          <dd>{field === 'description' ? 'Description updated' : field === 'completed_at' && values.completion_precision === 'date' ? String(values.completion_local_date) : taskDisplayValue(value, field, zone, proposal?.references)}</dd></div>)}</dl> : null}
      </div>
    })}
    {receipt.effects?.stopped_actual_ids?.length ? <p>{receipt.effects.stopped_actual_ids.length} running Actual Blocks stopped.</p> : null}
    {receipt.effects?.removed_plan_ids?.length ? <p>{receipt.effects.removed_plan_ids.length} future Planned Blocks removed.</p> : null}
    {receipt.target_ids?.length ? <p>Undid changes to {receipt.target_ids.map(id => 'Task #' + id).join(', ')}.</p>
      : receipt.target_id != null ? <p>Task #{receipt.target_id} · Completion undone · Tracking stayed stopped.</p> : null}
    <p><small>Saved {formatInstant(receipt.committed_at, zone)}</small></p>
    {result.undo_result ? <>
      <p><small>{result.undo_result.status === 'applied'
        ? genericUndo ? 'Task changes subsequently undone.' : 'Completion subsequently undone. Tracking stayed stopped. The original saved receipt remains historical.'
        : result.undo_result.status === 'conflict' ? 'Undo unavailable because the saved state changed.'
        : receipt.undo?.limitations ?? (genericUndo ? 'Undo available.' : 'Completion Undo available. Tracking stays stopped.')}</small></p>
      {result.undo_result.receipt?.target_ids?.length ? <p>Undo affected {result.undo_result.receipt.target_ids.map(id => 'Task #' + id).join(', ')}.</p> : null}
      {result.undo_result.status === 'available' ? <footer><button type="button" disabled={!onUndo || busy} onClick={onUndo}>
        {busy ? 'Undoing…' : genericUndo ? 'Undo Task changes' : 'Undo completion'}
      </button></footer> : null}
    </> : null}
  </section>
}

const message = (error: unknown, fallback: string) => error instanceof Error && error.message ? error.message : fallback

function TaskProposalReview({ store, entry, conversationBusy }: { store: TaskProposalStore; entry: TaskProposalEntry; conversationBusy: boolean }) {
  const [submissions] = useState(() => store.submissions ?? createTaskSubmissions())
  useSyncExternalStore(submissions.subscribe, submissions.records)
  const [descriptions, setDescriptions] = useState<TaskProposal | null>(null)
  const { proposal } = entry
  const id = proposal.operation_id
  const record = submissions.latest(id)
  const result = record?.result ?? entry.result ?? null
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => { const timer = window.setInterval(() => setNow(Date.now()), 30000); return () => window.clearInterval(timer) }, [])
  const status = entry.status === 'pending' && now >= Date.parse(proposal.expires_at) ? 'expired' : entry.status
  const update = (patch: Partial<TaskProposalEntry>) => store.update(id, patch)
  async function act(work: () => Promise<Partial<TaskProposalEntry> | void>, fallback: string) {
    if (store.get(id)?.busy) return
    update({ busy: true, error: null })
    try { update({ busy: false, ...(await work() ?? {}) }) }
    catch (error) {
      update({ busy: false, error: message(error, fallback), ...(error instanceof TaskProposalRejected && error.result ? { status: error.result.status, result: error.result } : {}) })
    }
  }
  const fromResult = (next: TaskOperationResult | null): Partial<TaskProposalEntry> => next
    ? { status: next.status === 'pending' && entry.status === 'suspended' && conversationBusy ? 'suspended' : next.status, result: next } : { status: 'checking' }
  const confirm = () => act(async () => fromResult(await submissions.confirm(descriptions ?? proposal)), 'Could not confirm. Check result before trying again.')
  const check = () => act(async () => {
    if (record && !record.resolved) { await submissions.check([record.submissionId]); return fromResult(submissions.latest(id)?.result ?? null) }
    return fromResult((await taskApi.statuses([{ operation_id: id }]))?.[0] ?? null)
  }, 'Could not check task changes. Check your connection and try again.')
  const retry = () => act(async () => fromResult(await submissions.retry(record!.submissionId)), 'Could not retry. Check result.')
  const undo = () => act(async () => { await submissions.undo(id); return fromResult(submissions.latest(id)?.result ?? null) }, 'Could not undo. Check result.')
  const keep = () => act(async () => fromResult(await taskApi.keep(proposal.proposal_id)), 'Could not keep this proposal. Try again.')
  const dismiss = () => act(async () => fromResult(await taskApi.dismiss(proposal.proposal_id)), 'Could not dismiss. Try again.')
  const refresh = () => act(async () => {
    const next = await taskApi.refresh(proposal.proposal_id)
    if (next.operation_id === id || next.conversation_id !== proposal.conversation_id || next.status !== 'pending' || !next.source_completed_at) throw new Error('Could not refresh review. Check the result or make a new request.')
    store.refreshed(id, next)
  }, 'Could not refresh review. Check the result or make a new request.')
  const loadDescriptions = () => act(async () => {
    const full = await taskApi.review(proposal.proposal_id)
    if (full.content_hash !== proposal.content_hash || full.operation_id !== id) throw new Error('The review changed. Review again before confirming.')
    if (full.review_targets.some(target => {
      const replacement = target.after.description
      return replacement != null && typeof replacement !== 'string'
    })) throw new Error('The full proposed description could not be loaded.')
    setDescriptions(full)
  }, 'Could not load the complete description review. Try again online.')

  if (result?.receipt) {
    const undoing = submissions.records().find(r => r.kind === 'undo' && r.originalOperationId === id && !r.resolved)
    return <>
      <TaskResult result={result} proposal={proposal} onUndo={() => void undo()} busy={entry.busy} />
      {undoing ? <p role="status">Undo outcome unknown. <button type="button" disabled={entry.busy} onClick={() => void act(async () => { await submissions.check([undoing.submissionId]) }, 'Could not check Undo.')}>Check Undo result</button></p> : null}
      {entry.error ? <p role="alert">{entry.error}</p> : null}
    </>
  }
  const unresolved = record && !record.resolved
  const needsDescription = proposal.description_review_available && !descriptions
  const confirmable = status === 'pending' && entry.sourceCompleted && !entry.busy && !unresolved
  return <section className={`assistant-proposal${status === 'pending' ? ' is-live' : ''}`} aria-label="Task proposal">
    <header><span aria-hidden className="assistant-proposal-dot" /><h3>{proposal.review_targets.length > 1 ? `${proposal.review_targets.length} changes to review together` : 'Task change'}</h3></header>
    {proposal.review_targets.map((target, index) => <div key={index}>{index > 0 ? <hr /> : null}<ReviewTarget proposal={proposal} target={target} descriptions={descriptions} /></div>)}
    {proposal.review_targets.length > 1 && status === 'pending' ? <p><small>All changes will be saved together. Nothing saved yet.</small></p> : null}
    <p role="status"><small>{entry.busy && record && !record.resolved ? 'Submitting Task changes…' : creationOnly(proposal) && status === 'pending' ? 'Not saved yet' : taskStatusLabel(status, result)}</small></p>
    {entry.error ? <p role="alert">{entry.error}</p> : null}
    <footer>
      {['draft', 'pending', 'stale', 'expired', 'suspended'].includes(status) ? <button type="button" disabled={entry.busy || !entry.sourceCompleted} onClick={() => void dismiss()}>Dismiss proposal</button> : null}
      {status === 'suspended' ? <button type="button" disabled={entry.busy || conversationBusy} onClick={() => void keep()}>Keep previous proposal</button> : null}
      {status === 'stale' || status === 'expired' ? <button type="button" disabled={entry.busy} onClick={() => void refresh()}>Refresh review</button> : null}
      {unresolved && result?.submission?.state === 'not_seen' ? <button type="button" disabled={entry.busy} onClick={() => void retry()}>Retry</button> : null}
      {!['draft', 'pending'].includes(status) || unresolved ? <button type="button" disabled={entry.busy || !entry.sourceCompleted} onClick={() => void check()}>{entry.busy ? 'Checking…' : 'Check result'}</button> : null}
      {needsDescription && status === 'pending'
        ? <button type="button" className="assistant-proposal-confirm" disabled={entry.busy} onClick={() => void loadDescriptions()}>Review description</button>
        : status === 'pending' ? <button type="button" className="assistant-proposal-confirm" disabled={!confirmable || needsDescription} onClick={() => void confirm()}>{entry.busy ? 'Confirming…' : taskConfirmationLabel(proposal)}</button> : null}
    </footer>
    {result && !['pending', 'suspended'].includes(status) ? <TaskResult result={result} proposal={proposal} /> : null}
  </section>
}

/** A Task Proposal slot in the transcript: the original review and any refreshed review that replaced it. */
export function TaskProposalCard({ store, operationId, conversationBusy = false }: { store: TaskProposalStore; operationId: string; conversationBusy?: boolean }) {
  useSyncExternalStore(store.subscribe, store.getVersion)
  const chain = store.chain(operationId)
  return <>{chain.map(entry => <TaskProposalReview key={entry.proposal.operation_id} store={store} entry={entry} conversationBusy={conversationBusy} />)}</>
}
