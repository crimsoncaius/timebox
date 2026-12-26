import { ApiHttpError, apiResponse } from '../../lib/api/client'
import { refreshCommands } from './commands'
import type { AssistantScreen } from './assistantScreen'

export const assistantCapabilities = ['account_policy_v1', 'questions_v1', 'tracking_proposal_v1', 'tracking_proposal_v2', 'activity_cards_v1', 'plan_card_v1', 'answer_reset_v1', 'planning_proposal_v1', 'domain_proposals_v1']

export const post = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) })

export function assistantError(error: unknown) {
  if (error instanceof TypeError) return 'Cannot reach Timebox. Check your connection and retry.'
  if (error instanceof Error && error.name === 'TimeoutError') return 'Timebox took too long to respond. Please retry.'
  return error instanceof Error ? error.message : 'Could not connect to Timebox. Please retry.'
}

export async function streamAssistant(
  path: string,
  run: string,
  question: string,
  signal: AbortSignal,
  onEvent: (kind: string, data: Record<string, unknown>) => void,
  screen?: AssistantScreen,
  replyTo?: string,
  accepted?: () => void,
): Promise<'complete' | 'stopped'> {
  const response = await apiResponse(path, {
    ...post({ background_v1: true, run_id: run, message: question, reply_to: replyTo, tracking_mode: replyTo ? 'confirm' : 'account', capabilities: assistantCapabilities, screen }),
    signal,
  }, 135_000)
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new ApiHttpError(response.status, typeof error?.detail === 'string' && error.detail.trim()
      ? error.detail : `Could not start Assistant (HTTP ${response.status}). Please retry.`)
  }
  accepted?.()
  refreshCommands()
  if (!response.body) throw new Error('Timebox returned no response. Please retry.')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let sequence = 0
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) throw new Error('Connection lost before the response finished. Please retry.')
      buffer += decoder.decode(value, { stream: true })
      let boundary: RegExpExecArray | null
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const lines = buffer.slice(0, boundary.index).split(/\r?\n/)
        buffer = buffer.slice(boundary.index + boundary[0].length)
        const kind = lines.find(line => line.startsWith('event:'))?.slice(6).trim() ?? ''
        const raw = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n')
        if (!raw) continue
        let data: Record<string, unknown>
        try {
          data = JSON.parse(raw)
          if (data?.run_id !== run || data.sequence !== ++sequence) throw new Error()
        } catch {
          throw new Error('The response was interrupted. Please retry.')
        }
        if (kind === 'completed') return 'complete'
        if (kind === 'stopped') return 'stopped'
        if (kind === 'failed') throw new Error(typeof data.message === 'string' ? data.message : 'The response failed. Please retry.')
        onEvent(kind, data)
      }
    }
  } finally {
    void reader.cancel().catch(() => {})
  }
}
