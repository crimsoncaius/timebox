import type { AccountSession } from '../features/auth/stagingAuth'

export const multiUser = import.meta.env.MODE === 'multi-user'
let current: AccountSession | undefined

export function bindSession(session: AccountSession) {
  if (current && current.signal !== session.signal) throw new Error('Reload before switching accounts')
  current = session
}

export function plannerSession() {
  if (!multiUser) return undefined
  if (!current) throw new Error('Sign in required')
  current.signal.throwIfAborted()
  return current
}

export function plannerKey(key: string) {
  const session = plannerSession()
  return session ? `planner:${session.accountId}:${key}` : key
}
