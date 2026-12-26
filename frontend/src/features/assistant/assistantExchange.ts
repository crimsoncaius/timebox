import { readAssistantCard, type AssistantCard } from './assistantCardData'
import { parseServerProposal, type ServerProposal } from './serverProposals'
import type { TaskProposalStore } from './taskProposals'
import { parseTrackingProposal, type TrackingProposal } from './trackingProposal'
import type { SavedAttempt } from './useConversationHistory'

export type Exchange = {
  run: string
  question: string
  answer: string
  askUser?: import('./AssistantQuestion').Question
  replyTo?: string
  cards: AssistantCard[]
  cardRevision?: number
  status: 'running' | 'complete' | 'stopped' | 'interrupted'
  error?: string
  taskOperation?: string
  tracking?: TrackingProposal
  serverProposals?: ServerProposal[]
  saved?: SavedAttempt
  undoAvailable?: boolean
}

export function applyAssistantEvent(exchange: Exchange, kind: string, data: Record<string, unknown>, conversation: string, tasks: TaskProposalStore): Exchange {
  switch (kind) {
    case 'tracking_result':
      return { ...exchange, tracking: undefined, undoAvailable: data.undo_available === true,
        answer: String(data.message || (data.status === 'recorded' ? 'Saved' : 'Review this change in Assistant.')) }
    case 'text_delta':
      if (data.ask_user && typeof data.text === 'string') return { ...exchange, answer: data.text, askUser: data.ask_user as Exchange['askUser'] }
      return typeof data.text === 'string' ? { ...exchange, answer: exchange.answer + data.text } : exchange
    case 'answer_reset':
      return { ...exchange, answer: '', cards: [], cardRevision: (exchange.cardRevision ?? 0) + 1 }
    case 'tracking_proposal':
      if (exchange.tracking || exchange.serverProposals) throw new Error('Unexpected Tracking Proposal.')
      return { ...exchange, tracking: parseTrackingProposal(data) }
    case 'task_proposal':
      if (exchange.taskOperation || exchange.serverProposals) throw new Error('Unexpected Task Proposal.')
      return { ...exchange, taskOperation: tasks.add(data, conversation, exchange.run).operation_id }
    case 'planning_proposal':
    case 'domain_proposal': {
      if (exchange.serverProposals || exchange.tracking || exchange.taskOperation) throw new Error('Unexpected Assistant proposal.')
      const proposal = parseServerProposal(kind === 'planning_proposal' ? 'planning' : 'domain', data, conversation, exchange.run)
      return { ...exchange, serverProposals: [proposal] }
    }
    default: {
      const card = readAssistantCard(kind, data)
      if (!card || exchange.cards.some(existing => existing.snapshot_id === card.snapshot_id)) return exchange
      return { ...exchange, cards: [...exchange.cards, card] }
    }
  }
}

export function hasAssistantReply(exchange: Exchange) {
  return Boolean(exchange.answer.trim() || exchange.cards.length || exchange.tracking || exchange.taskOperation || exchange.serverProposals?.length)
}
