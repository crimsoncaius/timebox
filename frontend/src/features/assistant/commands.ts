export const commandsChanged = 'timebox:assistant-commands'

export type Command = {
  run_id: string
  conversation_id: string | null
  surface: 'quick' | 'internal' | 'ambient'
  question: string
  status: 'queued' | 'running' | 'completed' | 'interrupted' | 'stopped'
  private: boolean
  duration?: number
  suppress_banner?: boolean
  stop_requested: boolean
  elapsed_seconds: number
  step: string
  summary: string | null
  tracking_result?: { status: string; undo_available?: boolean; block_targets?: { date: string }[] } | null
}

export function refreshCommands() {
  window.dispatchEvent(new Event(commandsChanged))
}
