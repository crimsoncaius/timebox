import { useEffect, useState } from 'react'
import { useWorkouts } from '../workouts/useWorkouts'
import { getActivityRepository } from '../activity/activityRepository'
import { requestProposal, type ServerProposal } from './serverProposals'
import './proposals.css'

const statusLabels: Record<string, string> = {
  draft: 'Waiting for the response to finish.',
  applied: 'Applied.',
  dismissed: 'Dismissed.',
  cancelled: 'The conversation was closed.',
  stale: 'The reviewed data changed. Ask again to review the latest details.',
  replaced: 'A newer proposal replaced this one.',
  expired: 'This proposal expired. Ask again.',
  invalid: 'The response did not finish.',
  rejected: 'The change could not be applied.',
  checking: 'The result is unknown. Check with Timebox.',
}

export function ServerProposalCard({ proposal, sourceStatus, readOnly }: {
  proposal: ServerProposal
  sourceStatus: 'running' | 'complete' | 'stopped' | 'interrupted'
  readOnly: boolean
}) {
  const { context: workouts } = useWorkouts()
  const [busy, setBusy] = useState(false)
  const [updated, setUpdated] = useState<typeof proposal.state>()
  const state = updated ?? proposal.state
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (state.status !== 'pending' || now >= proposal.expiresAt) return
    const timer = window.setTimeout(() => setNow(Date.now()), Math.min(2 ** 31 - 1, proposal.expiresAt - now))
    return () => window.clearTimeout(timer)
  }, [now, proposal.expiresAt, state.status])

  const status = state.status === 'pending'
    ? now >= proposal.expiresAt ? 'expired' : sourceStatus === 'running' ? 'draft' : sourceStatus !== 'complete' ? 'invalid' : 'pending'
    : state.status
  const canAct = sourceStatus === 'complete' && !readOnly && !proposal.appliesOnDevice
  const label = proposal.kind === 'planning' ? 'Planning proposal' : proposal.domainKind === 'workout' ? 'Workout proposal' : 'Habit, Goal or Setting proposal'

  async function act(action: 'confirm' | 'dismiss' | 'check') {
    if (busy || !canAct) return
    setBusy(true)
    try {
      const result = await requestProposal(proposal, action)
      setUpdated(result)
      if (result.status === 'applied') {
        void getActivityRepository().refresh()
        if (proposal.domainKind === 'workout') void workouts?.store.refresh()
      }
    }
    catch { setUpdated({ status: 'checking' }) }
    finally { setBusy(false) }
  }

  return <section className="assistant-proposal" aria-label={label}>
    <header><h3>{proposal.title}</h3></header>
    <ul>{proposal.details.map((line, index) => <li key={index}>{line}</li>)}</ul>
    {proposal.appliesOnDevice && <p>This change applies on Android devices.</p>}
    {(busy || state.message || statusLabels[status]) && <p role="status">{busy ? 'Checking with Timebox…' : state.message ?? statusLabels[status]}</p>}
    {canAct && status === 'pending' && <footer>
      <button type="button" disabled={busy} onClick={() => void act('dismiss')}>Dismiss proposal</button>
      <button type="button" className="assistant-proposal-confirm" disabled={busy} onClick={() => void act('confirm')}>{proposal.confirmLabel}</button>
    </footer>}
    {canAct && status === 'checking' && <footer>
      <button type="button" disabled={busy} onClick={() => void act('check')}>Check result</button>
    </footer>}
  </section>
}
