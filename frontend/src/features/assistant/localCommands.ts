import { ApiHttpError, apiResponse } from '../../lib/api/client'
import { plannerSession } from '../../lib/plannerSession'
import { post } from './assistantStream'
import { refreshCommands } from './commands'

export type Anchor = { owner: string; provider: string; timezone: string; cursor: number; server_time: string }
export type SavedCommand = {
  body: { run_id: string; message: string; conversation_id?: string | null; [key: string]: unknown }
  capture: { version: number; anchor?: Anchor; captured_at: string; reviewed?: boolean; quick?: boolean }
  state?: string
  reason?: string
}
export function capturedTime(capture: SavedCommand['capture']) {
  const date = new Date(capture.captured_at)
  const timeZone = capture.anchor?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone
  try {
    return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short', timeZone }) + ' · ' + timeZone
  } catch {
    return capture.captured_at
  }
}

const prefix = (owner = plannerSession()?.accountId ?? 'local') =>
  'timebox:submissions:' + JSON.stringify([import.meta.env.VITE_API_BASE_URL || '/api', owner]) + ':'
export const changed = 'timebox:local-command'
const active = new Set<string>()
const publish = () => window.dispatchEvent(new Event(changed))
const rowKey = (row: SavedCommand) => prefix() + row.body.run_id

function all(scope: string) {
  return Object.keys(localStorage).filter((k) => k.startsWith(scope) && !k.endsWith(':anchor'))
}
export function pendingLocal() {
  try {
    return all(prefix())
      .filter((key) => !active.has(key))
      .map((k) => JSON.parse(localStorage.getItem(k)!) as SavedCommand)
      .sort((a, b) => a.capture.captured_at.localeCompare(b.capture.captured_at))
  } catch {
    return []
  }
}
export function confirmDiscard(owner: string) {
  const keys = all(prefix(owner))
  if (
    keys.length &&
    !window.confirm(
      'Unsent commands are saved on this device. Discard and sign out? Select Cancel to stay signed in until sent.',
    )
  )
    return false
  keys.forEach((k) => localStorage.removeItem(k))
  localStorage.removeItem(prefix(owner) + 'anchor')
  return true
}
function capture(capturedAt = new Date().toISOString()) {
  return {
    version: 1,
    anchor: JSON.parse(localStorage.getItem(prefix() + 'anchor') || 'null') ?? undefined,
    captured_at: capturedAt,
  }
}
export function stage(body: SavedCommand['body'], quick = false, capturedAt?: string) {
  const key = prefix() + body.run_id
  try {
    localStorage.setItem(key, JSON.stringify({ body, capture: { ...capture(capturedAt), quick } }))
    active.add(key)
  } catch {
    return
  }
  function remove() {
    localStorage.removeItem(key)
    active.delete(key)
    publish()
  }
  return {
    remove,
    thread(id: string) {
      const stored = localStorage.getItem(key)
      if (stored)
        localStorage.setItem(
          key,
          JSON.stringify({ ...JSON.parse(stored), body: { ...body, conversation_id: id } }),
        )
    },
    wait(error: unknown) {
      if (!active.has(key)) return false
      const unavailable = error instanceof ApiHttpError
        ? [502, 503, 504].includes(error.status)
        : error instanceof TypeError || error instanceof DOMException ||
          (error instanceof Error && (error.cause instanceof TypeError || error.name === 'TimeoutError')) ||
          !navigator.onLine
      if (!unavailable) {
        remove()
        return false
      }
      active.delete(key)
      publish()
      return true
    },
  }
}
export function editLocal(row: SavedCommand, value?: string) {
  const key = rowKey(row)
  if (active.has(key) || !localStorage.getItem(key)) return
  if (!value) localStorage.removeItem(key)
  else
    localStorage.setItem(
      key,
      JSON.stringify({
        body: { ...row.body, message: value },
        capture: row.state ? { ...capture(), reviewed: true } : row.capture,
      }),
    )
  publish()
  refreshCommands()
}
export async function reconcileLocal(anchor?: Anchor) {
  if (!anchor || anchor.owner !== (plannerSession()?.accountId ?? 'local')) return
  const scope = prefix()
  try {
    localStorage.setItem(scope + 'anchor', JSON.stringify(anchor))
  } catch {
    return
  }
  for (const row of pendingLocal()) {
    const key = rowKey(row)
    if (prefix() !== scope || active.has(key) || row.state || !localStorage.getItem(key)) continue
    if (!row.capture.anchor || row.capture.version !== 1) {
      localStorage.setItem(
        key,
        JSON.stringify({ ...row, state: 'review', reason: 'Check the saved time and account before sending.' }),
      )
      publish()
      continue
    }
    active.add(key)
    try {
      const response = await apiResponse(
        '/assistant/commands/reconcile',
        post({ ...row, capture: { ...row.capture, checked_at: new Date().toISOString() } }),
      )
      if (scope !== prefix() || !localStorage.getItem(key)) return
      if (!response.ok && response.status !== 422) return
      const result = response.ok
        ? await response.json()
        : { state: 'review', reason: 'This version needs review. Edit the command to continue.' }
      if (scope !== prefix() || !localStorage.getItem(key)) return
      if (result.state === 'accepted') {
        localStorage.removeItem(key)
        refreshCommands()
      } else localStorage.setItem(key, JSON.stringify({ ...row, state: result.state, reason: result.reason }))
    } catch {
      return
    } finally {
      active.delete(key)
      publish()
    }
  }
}
