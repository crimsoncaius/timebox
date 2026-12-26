import { createContext } from 'react'
import type { Question } from './AssistantQuestion'

export type Target = { lane: string; id?: number; item_id?: number; date?: string; name?: string }
export type Notice = {
  id: string
  run_id: string
  version: number
  conversation_id: string | null
  section: 'running' | 'attention' | 'recent'
  group: string
  time: string
  title: string
  detail: string
  status: string
  unread: boolean
  recovery?: { label: string; provider: string }
  source?: string
  remaining?: Target[]
  undo_options?: { key: string; label: string; safe: boolean }[]
  question?: Question
  actions: string[]
  targets: Target[]
}
export type Inbox = {
  links?: Notice[]
  anchor?: import('./localCommands').Anchor
  timezone?: string
  channel_items?: { id: string; version: number }[]
  alert?: Notice
  duration?: number
  server_time?: string
  enabled: boolean
  revision: number
  items: Notice[]
}
export const Bell = createContext<{
  toggle: () => void
  open: boolean
  unread: number
  attention: boolean
} | null>(null)
export const openExchange = 'timebox:notification-exchange'
export const interacted = 'timebox:notification-interaction'

export function destination(target: Target) {
  if (target.lane === 'task' && target.id) return '/battle-plan?task=' + target.id
  if (!target.date) return
  if (target.lane === 'habit') {
    const item = target.item_id ? ':' + target.item_id : ''
    return '/habits?week=' + target.date + (target.id ? '&habit=' + target.id + item : '')
  }
  return '/day/' + target.date + (target.id ? '?block=' + target.id : '')
}
