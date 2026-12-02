import type { TrackingProposal } from './trackingProposal'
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

export type SavedCard = {
  schema_version: number
  snapshot_id: string
  read_at: string
  reporting_timezone: string
  date?: string
  start?: string
  end?: string
  planned_blocks?: { name: string | null; task_title: string | null; task_type: string; start_minute: number; end_minute: number }[]
  blocks?: { id: number; lane: string; name: string | null; task_title: string | null; task_type: string; start_at: string; end_at: string }[]
  types?: { task_type: string; period: string; planned_seconds?: number | null; actual_seconds?: number | null }[]
  rows?: { id: number; title: string; lifecycle: string }[]
  recurring_not_materialized?: boolean
  actual_unavailable_reason?: string | null
}

type SavedTaskProposal = {
  review: {
    proposal_id: string
    status: string
    review_targets: { before: { title?: string } | null; after: { title?: string } | null }[]
  }
  result: { undo_result: { status: string } | null }
}

type SavedTrackingProposal = {
  action: 'track' | 'stop'
  block_name: string | null
  task_types: { path: string }[]
  at: string | null
}

export type Exchange = {
  run: string
  question: string
  answer: string
  error?: string
  taskOperation?: string
  tracking?: TrackingProposal
  cards?: SavedCard[]
  saved?: SavedAttempt
}

export type SavedAttempt = {
  run_id: string
  question: string
  answer: string
  status: 'completed' | 'interrupted' | 'stopped' | 'running'
  acknowledged: boolean
  error: string | null
  cards: SavedCard[]
  task_proposals: SavedTaskProposal[]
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

export function useConversationHistory(restore: (exchanges: Exchange[]) => void) {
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
    remember(transcript.conversation_id)
    previous.current = transcript.attempts.flatMap(a => a.status === 'completed' && !a.acknowledged ? [a.run_id] : [])
    setClosed(transcript.closed_at !== null)
    setRunning(transcript.attempts.some(attempt => attempt.status === 'running'))
    setRestoreFailed(false)
    restore(transcript.attempts.map(a => ({
      run: a.run_id, question: a.question, answer: a.answer, error: a.error ?? undefined, cards: a.cards, saved: a,
    })))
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

  async function startNew() {
    setLoading(true); setError('')
    try {
      if (current.current) await fetchVoid(`${endpoint}/${current.current}`, { method: 'DELETE' })
      remember(null); previous.current = []; setClosed(false); setRunning(false); setRestoreFailed(false); restore([])
    } catch (error) { setError(readableError(error)) }
    finally { setLoading(false) }
  }

  return { current, previous, remember, open, startNew, loading, closed, running, error, restoreFailed }
}
