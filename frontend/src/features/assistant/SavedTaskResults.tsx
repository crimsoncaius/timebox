import { useState, useSyncExternalStore } from 'react'
import { Link } from 'react-router-dom'
import { isGenericUndo, taskKindLabel } from './taskPresentation'
import type { TaskTargetKind } from './taskProposals'

type SavedTaskResult = {
  status: string;
  submission?: { state: string } | null;
  receipt?: { target_ids?: number[]; undo?: { limitations?: string }; changes?: {
    target_id: number; kind: string; approved_after_values: Record<string, unknown>
  }[] } | null;
  undo_result?: { status: string; receipt?: { target_ids?: number[] } | null } | null;
}

type SavedTaskRecord = {
  operationId: string;
  submissionId: string;
  submittedAt: string;
  kind: 'confirm' | 'undo';
  resolved: boolean;
  dismissed?: boolean;
  result?: SavedTaskResult | null;
}

type SavedTaskStore = {
  subscribe: (listener: () => void) => () => void;
  records: () => readonly SavedTaskRecord[];
  check: () => Promise<void>;
  dismiss: (submissionId: string) => void;
  retry: (submissionId: string) => Promise<unknown>;
  undo: (operationId: string) => Promise<unknown>;
}

const statusLabels: Record<string, string> = {
  cancelled: 'The proposal was cancelled.',
  expired: 'The proposal expired.',
  stale: 'The reviewed Task changed. Review the current details before confirming again.',
  replaced: 'A newer proposal replaced this one.',
  invalid: 'The proposal could not be applied.',
  rejected: 'Timebox rejected this submission.',
  rolled_back: 'Timebox rolled back this submission.',
}

function resultLabel(record: SavedTaskRecord) {
  const result = record.result
  if (result?.receipt) {
    if (record.kind === 'undo') return isGenericUndo(result) ? 'Task changes undone.' : 'Completion undone. Tracking stayed stopped.'
    if (result.undo_result?.status === 'applied') return isGenericUndo(result) ? 'Task changes were later undone.' : 'Task changes applied. Completion was later undone.'
    return 'Task changes applied.'
  }
  if (result?.submission?.state === 'not_seen' && !record.resolved) return 'Timebox has yet to see this submission. Its outcome is still unknown.'
  return statusLabels[result?.status ?? ''] ?? statusLabels[result?.submission?.state ?? ''] ?? 'The outcome still needs checking.'
}

export function SavedTaskResults({ store }: { store: SavedTaskStore }) {
  const records = useSyncExternalStore(store.subscribe, store.records).filter(record => !record.dismissed)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (!records.length) return null

  async function work(action: () => void | Promise<unknown>, failure: string) {
    setBusy(true)
    setError('')
    try { await action() }
    catch { setError(failure) }
    finally { setBusy(false) }
  }

  return <section className="assistant-card" aria-labelledby="saved-task-results-heading">
    <h3 id="saved-task-results-heading">Saved task results</h3>
    {records.some(record => !record.resolved) && <>
      <p>Some Task changes still need checking.</p>
      <button type="button" disabled={busy} onClick={() => void work(() => store.check(), 'Could not check saved Task results. Try again online.')}>Check result</button>
    </>}
    {error && <p role="alert">{error}</p>}
    <ul className="assistant-card-rows">
      {records.map(record => <li key={record.submissionId}>
        <h4>{record.kind === 'undo' ? record.result && isGenericUndo(record.result) ? 'Task changes Undo' : 'Undo result' : 'Task changes'}</h4>
        <p className="assistant-card-meta">Submitted {new Date(record.submittedAt).toLocaleString()}</p>
        <p role="status">{resultLabel(record)}</p>
        {!!record.result?.receipt?.target_ids?.length && <p>Undo affected {record.result.receipt.target_ids.map(id => 'Task #' + id).join(', ')}.</p>}
        {!!record.result?.receipt?.changes?.length && <details>
          <summary>View saved result</summary>
          <ul className="assistant-card-rows">{record.result.receipt.changes.map(change => {
            const fields = change.approved_after_values
            const title = typeof fields.title === 'string' ? fields.title : `${taskKindLabel[change.kind as TaskTargetKind] ?? 'Task'} #${change.target_id}`
            return <li key={`${change.kind}:${change.target_id}`}>
              <p>{title}</p>
              {typeof fields.checked === 'boolean' && <p>{fields.checked ? 'Checked' : 'Unchecked'}</p>}
              {typeof fields.ready_to_plan === 'boolean' && <p>{fields.ready_to_plan ? 'Ready to Plan' : 'Removed from Ready to Plan'}</p>}
              {'description' in fields && <p>Description updated</p>}
              {change.kind !== 'subtask' && change.kind !== 'series' && fields.state !== 'deleted' && <Link to={`/battle-plan?task=${change.target_id}`}>Open Task</Link>}
            </li>
          })}</ul>
        </details>}
        {!record.resolved && record.result?.submission?.state === 'not_seen' &&
          <button type="button" disabled={busy} onClick={() => void work(() => store.retry(record.submissionId), 'Could not confirm the result. Check it again.')}>Retry same submission</button>}
        {record.resolved && record.result?.undo_result?.status === 'available' &&
          <button type="button" disabled={busy} onClick={() => void work(() => store.undo(record.operationId), 'Could not confirm the Undo result. Check it again.')}>Undo</button>}
        {record.resolved && <button type="button" disabled={busy}
          onClick={() => void work(() => store.dismiss(record.submissionId), 'Could not dismiss this result. Please try again.')}>Dismiss saved result</button>}
      </li>)}
    </ul>
  </section>
}
