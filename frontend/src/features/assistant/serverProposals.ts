import { protocolHeaders } from '../../lib/api/client'
import { post } from './assistantStream'

export type ProposalKind = 'planning' | 'domain'
export type ProposalState = { status: string; message?: string }
export type ServerProposal = {
  id: string
  kind: ProposalKind
  title: string
  details: string[]
  confirmLabel: string
  appliesOnDevice: boolean
  expiresAt: number
  state: ProposalState
}

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const statuses = new Set(['draft', 'pending', 'applied', 'dismissed', 'cancelled', 'stale', 'replaced', 'invalid', 'expired', 'rejected', 'checking'])

export function proposalState(data: Record<string, unknown>): ProposalState {
  const receipt = data.receipt as Record<string, unknown> | null | undefined
  const message = data.message ?? receipt?.message
  return {
    status: typeof data.status === 'string' && statuses.has(data.status) ? data.status : 'checking',
    message: typeof message === 'string' ? message : undefined,
  }
}

export function parseServerProposal(kind: ProposalKind, data: Record<string, unknown>, conversation: string, run: string): ServerProposal {
  const expiresAt = Date.parse(String(data.expires_at))
  if (data.schema_version !== 1 || typeof data.proposal_id !== 'string' || !uuid.test(data.proposal_id)
    || data.conversation_id !== conversation || data[kind === 'planning' ? 'originating_run_id' : 'run_id'] !== run
    || typeof data.title !== 'string' || !Number.isFinite(expiresAt)) throw new Error('Invalid Assistant proposal.')
  const { proposal_id: id, title } = data
  if (kind === 'planning') {
    if (!Array.isArray(data.details) || !data.details.every(line => typeof line === 'string') || typeof data.confirm_label !== 'string')
      throw new Error('Invalid Planning Proposal.')
    return { id, kind, title, details: data.details, confirmLabel: data.confirm_label, appliesOnDevice: false, expiresAt, state: { status: 'pending' } }
  }
  if (!['habit_ticks', 'time_goal', 'setting'].includes(String(data.kind)) || (data.applier !== 'server' && data.applier !== 'device')
    || !Array.isArray(data.changes) || !data.changes.length
    || !data.changes.every(change => change && typeof change.summary === 'string')
    || (data.notes != null && (!Array.isArray(data.notes) || !data.notes.every(note => typeof note === 'string'))))
    throw new Error('Invalid Habit, Goal or Setting Proposal.')
  return {
    id, kind, title, details: [...data.changes.map(change => change.summary), ...(data.notes ?? [])],
    confirmLabel: 'Confirm', appliesOnDevice: data.applier === 'device', expiresAt, state: proposalState(data),
  }
}

export async function requestProposal(proposal: ServerProposal, action: 'confirm' | 'dismiss' | 'check'): Promise<ProposalState> {
  const path = `/assistant/${proposal.kind}-proposals/${proposal.id}${action === 'check' ? '' : `/${action}`}`
  const reply = await fetch(`${import.meta.env.VITE_API_BASE_URL || '/api'}${path}`, {
    ...(action === 'check' ? {} : post({})),
    headers: { 'Content-Type': 'application/json', ...protocolHeaders() },
    signal: AbortSignal.timeout(30_000),
  })
  const data = await reply.json()
  if ((reply.ok && reply.status !== 202 && (data.schema_version !== 1 || data.proposal_id !== proposal.id)) ||
    (data.proposal_id != null && data.proposal_id !== proposal.id)) throw new Error('Proposal result does not match the request.')
  // Domain conflicts carry a terminal state in the response body.
  const state = proposalState(data)
  if ((!reply.ok && ['draft', 'pending', 'checking'].includes(state.status)) || reply.status === 202) {
    return { status: 'checking', message: state.message }
  }
  return state
}
