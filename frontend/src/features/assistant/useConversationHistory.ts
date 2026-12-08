import type { TaskOperationResult, TaskProposal } from './taskProposals'
import { parseServerProposal, proposalState, type ServerProposal } from './serverProposals'
import { useCallback, useEffect, useRef, useState } from 'react'
import { fetchJson, fetchVoid } from '../../lib/api/client'

export type ConversationEntry = {
  conversation_id: string
  title: string
  preview: string
  created_at: string
  updated_at: string
  closed_at: string | null
}

type SavedTaskProposal = { review: TaskProposal; result: TaskOperationResult }

type SavedTrackingProposal = {
  action: 'track' | 'stop' | 'backfill' | 'edit' | 'split' | 'delete'
  block_name: string | null
  task_types: { path: string }[]
  at: string | null
  start?: string | null
  end?: string | null
  target?: { name: string | null; start_at: string; end_at: string | null }
}

export type SavedAttempt = {
  run_id: string
  question: string
  answer: string
  status: 'completed' | 'interrupted' | 'stopped' | 'running'
  acknowledged: boolean
  error: string | null
  cards: Record<string, unknown>[]
  task_proposals: SavedTaskProposal[]
  planning_proposal?: { review: Record<string, unknown>; result: Record<string, unknown> } | null
  domain_proposals?: Record<string, unknown>[]
  tracking_proposal: SavedTrackingProposal | null
  tracking_proposal_status: string | null
  tracking_mode: 'review_later' | 'confirm'
  tracking_result: { status: string; name?: string; message?: string } | null
}

type Transcript = ConversationEntry & { attempts: SavedAttempt[] }
export type HistoryPage = { items: ConversationEntry[]; next_before: string | null }
export const endpoint = '/assistant/conversations'
const activeKey = `timebox.assistant.conversation:${import.meta.env.VITE_API_BASE_URL || '/api'}`
export const readableError = (error: unknown) => error instanceof Error ? error.message : 'Could not load conversation history.'

export function useConversationHistory(restore: (attempts: SavedAttempt[], id: string | null) => void) {
  const current = useRef<string | null>(sessionStorage.getItem(activeKey))
  const previous = useRef<string[]>([])
  const [loading, setLoading] = useState(current.current !== null)
  const [closed, setClosed] = useState(false)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const [restoreFailed, setRestoreFailed] = useState(false)

  const remember = useCallback((id: string | null) => {
    current.current = id
    if (id) sessionStorage.setItem(activeKey, id)
    else sessionStorage.removeItem(activeKey)
  }, [])

  const show = useCallback((transcript: Transcript) => {
    restore(transcript.attempts, transcript.conversation_id)
    remember(transcript.conversation_id)
    previous.current = transcript.attempts.flatMap(a => a.status === 'completed' && !a.acknowledged ? [a.run_id] : [])
    setClosed(transcript.closed_at !== null)
    setRunning(transcript.attempts.some(attempt => attempt.status === 'running'))
    setRestoreFailed(false)
  }, [remember, restore])

  useEffect(() => {
    const id = current.current
    if (!id) return
    const request = new AbortController()
    void fetchJson<Transcript>(`${endpoint}/${id}`, { signal: request.signal }).then(transcript => {
      if (!request.signal.aborted) show(transcript)
    }).catch((error: unknown) => {
      if (request.signal.aborted) return
      if (typeof error === 'object' && error && 'status' in error && error.status === 404) remember(null)
      else { setError(readableError(error)); setRestoreFailed(true) }
    }).finally(() => { if (!request.signal.aborted) setLoading(false) })
    return () => request.abort()
  }, [remember, show])

  async function open(id: string, resume = true) {
    setLoading(true); setError('')
    try {
      show(resume
        ? await fetchJson<Transcript>(`${endpoint}/${id}/resume`, { method: 'POST' })
        : await fetchJson<Transcript>(`${endpoint}/${id}`))
      return true
    }
    catch (error) { setError(readableError(error)); return false }
    finally { setLoading(false) }
  }

  async function startNew(onClosed: () => void) {
    setLoading(true); setError('')
    try {
      if (current.current) await fetchVoid(`${endpoint}/${current.current}`, { method: 'DELETE' })
      onClosed()
      remember(null); previous.current = []; setClosed(false); setRunning(false); setRestoreFailed(false); restore([], null)
    } catch (error) { setError(readableError(error)) }
    finally { setLoading(false) }
  }

  return { current, previous, remember, open, startNew, loading, closed, running, error, restoreFailed }
}

export function restoreServerProposals(attempt: SavedAttempt, conversation: string): ServerProposal[] {
  const planning = attempt.planning_proposal
  const domain = (attempt.domain_proposals ?? []).map(data => parseServerProposal('domain', data, conversation, attempt.run_id))
  if (!planning) return domain
  const proposal = parseServerProposal('planning', planning.review, conversation, attempt.run_id)
  if (planning.result.proposal_id !== proposal.id) throw new Error('Saved proposal and result do not match.')
  return [{ ...proposal, state: proposalState(planning.result) }, ...domain]
}
