import { vi } from 'vitest'
import type { ActivitySnapshot } from '../activity/activityRepository'

type Command = (kind: 'start' | 'switch' | 'stop', taskTypeId?: number, name?: string, retryOnly?: boolean, selection?: unknown,
  timing?: { at?: string; targetId: number | null }, onOperation?: (id: string) => void) => Promise<boolean>

/** A minimal in-memory stand-in for the activity journal used by Assistant cards. */
export function fakeActivityRepository(initial: ActivitySnapshot | null, now: number) {
  const listeners = new Set<() => void>()
  const undone = new Set<(id: string) => void>()
  const repo = {
    state: { snapshot: initial, pending: false, busy: false, error: null as string | null, offline: false },
    subscribe: (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener) } },
    getSnapshot: () => repo.state,
    now: () => now,
    refresh: vi.fn(async () => {}),
    command: vi.fn<Command>(async () => true),
    subscribeUndone: (listener: (id: string) => void) => { undone.add(listener); return () => { undone.delete(listener) } },
    publish(snapshot?: ActivitySnapshot, error: string | null = null) {
      repo.state = { ...repo.state, snapshot: snapshot ?? repo.state.snapshot, error }
      listeners.forEach(listener => listener())
    },
    undo(operationId: string) { undone.forEach(listener => listener(operationId)) },
  }
  return repo
}
