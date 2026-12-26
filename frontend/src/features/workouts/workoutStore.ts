import { ApiHttpError, fetchJson } from '../../lib/api/client'
import { errorMessage } from '../../lib/errors'
import { observed, preview, sameObservation, sameSet, type Command, type Snapshot, type Workout, type Write } from './workoutModel'

const path = '/activity/workouts'
type Issue = { message: string; disabled?: true }
type Pending = {
  write: Write; observed: ReturnType<typeof observed> | string; attempted?: number; issue?: Issue
  // What the user saw when confirming a deletion, so a later review can point out newer work.
  before?: Workout
}
export type Reviewed = { id: string; snapshot: Snapshot }
type Saved = { snapshot: Snapshot | null; queue: Pending[] }
type Conflict = { id: string; message: string }
type State = { snapshot: Snapshot | null; pending: Pending[]; conflict: Conflict | null; error: string | null }
const pendingRow = (write: Write, seen: Snapshot): Pending => ({
  write, observed: observed(seen, write),
  ...((write.action === 'discard' || write.action === 'remove') && { before: seen.workouts[write.workout] }),
})
const disabledIssue: Issue = { message: 'Workouts is disabled. Enable it to review this change.', disabled: true }

export class WorkoutStore {
  private state: State = { snapshot: null, pending: [], conflict: null, error: null }
  private listeners = new Set<() => void>()
  private saved: Saved
  private syncing = false
  private requested = false

  private key: string
  private onActivityChanged: () => void

  constructor(key: string, onActivityChanged: () => void) {
    this.key = key
    this.onActivityChanged = onActivityChanged
    this.saved = this.read()
    this.publish()
  }

  private read = (): Saved => {
    try {
      const raw = localStorage.getItem(this.key)
      if (raw) return JSON.parse(raw)
    } catch { /* Continue with a fresh snapshot if the browser cleared the cache. */ }
    return { snapshot: null, queue: [] }
  }

  private publish(error = this.state.error) {
    const { snapshot, queue } = this.saved
    const [first] = queue
    this.state = {
      snapshot: snapshot && preview(snapshot, queue.map(pending => pending.write)),
      pending: queue,
      conflict: first?.issue ? { id: first.write.operation_id, message: first.issue.message } : null,
      error,
    }
    this.listeners.forEach(listener => listener())
  }

  getState = () => this.state
  getServerSnapshot = () => this.saved.snapshot
  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }

  private change = async (update: (saved: Saved) => Saved) => {
    const change = () => {
      const disk = this.read()
      const next = update({ ...disk, snapshot: disk.snapshot ?? this.saved.snapshot })
      localStorage.setItem(this.key, JSON.stringify(next))
      this.saved = next
      this.publish(null)
    }
    if (navigator.locks) await navigator.locks.request(this.key, change)
    else change()
  }

  storageChanged = (event: StorageEvent) => {
    if (event.key !== this.key) return
    this.saved = this.read()
    this.publish()
  }

  submit = async (command: Command, at = new Date().toISOString(), baseline?: Snapshot): Promise<string | null> => {
    const write = { ...command, at, operation_id: crypto.randomUUID() }
    try {
      await this.change(saved => {
        if (!saved.snapshot) throw new Error('Open Workouts online before recording offline.')
        const [first, ...rest] = saved.queue
        const enabling = write.action === 'configure' && write.settings.enabled === true
        if (enabling && !saved.snapshot.enabled && first && (first.issue || first.write.action !== 'configure')) {
          const enable = { write, observed: observed(saved.snapshot, write) }
          const held = { ...first, issue: first.issue ?? disabledIssue }
          return { ...saved, queue: [enable, held, ...rest] }
        }
        const view = preview(saved.snapshot, saved.queue.map(row => row.write))
        return { ...saved, queue: [...saved.queue, pendingRow(write, baseline ?? view)] }
      })
    } catch (error) {
      this.publish(errorMessage(error, 'Could not keep this change on this device.'))
      return null
    }
    void this.refresh()
    return write.operation_id
  }

  /** Resolve the reviewed change. Retry holds it again if the saved work no longer matches the reviewed snapshot. */
  review = async (retry: boolean, { id, snapshot: seen }: Reviewed) => {
    try {
      await this.change(saved => ({
        ...saved,
        queue: saved.queue.flatMap(row => {
          if (row.write.operation_id !== id || !row.issue) return [row]
          if (!retry) return []
          if (row.issue?.disabled && row.attempted !== undefined) return [{ ...row, issue: undefined }]
          const write = { ...row.write }
          if (write.action === 'edit' || write.action === 'delete') {
            const lift = seen.workouts[write.workout]?.exercises.find(item => item.id === write.exercise)
            write.expected_set = lift?.sets.find(set => set.id === write.set_id)
          }
          // A reviewed deletion must follow the Day edit that caused the conflict.
          // Automatic retries keep the original timestamp for receipt replay.
          if (write.action === 'discard' && write.delete_time) write.at = new Date().toISOString()
          if (write.action === 'start') write.expected_current = seen.current
          return [pendingRow(write, seen)]
        }),
      }))
      void this.refresh()
    } catch (error) {
      this.publish(errorMessage(error, 'Could not update the pending change.'))
    }
  }

  private saveSnapshot = async (snapshot: Snapshot, completed?: string) => {
    const previous = this.saved.snapshot
    try {
      await this.change(saved => ({ snapshot, queue: saved.queue.filter(row => row.write.operation_id !== completed) }))
    } catch (error) {
      if (this.saved.queue.length) throw error
      this.saved = { ...this.saved, snapshot }
      this.publish(null)
    }
    if (previous && previous.current !== snapshot.current) this.onActivityChanged()
  }

  refresh = async () => {
    this.requested = true
    if (this.syncing) return
    this.syncing = true
    const sync = async () => {
      try {
        do {
          this.requested = false
          this.saved = this.readWithSnapshot()
          let snapshot = await fetchJson<Snapshot>(path)
          await this.saveSnapshot(snapshot)
          while (this.saved.queue.length && !this.state.conflict) {
            const row = this.saved.queue[0]
            const { write } = row
            const id = write.operation_id
            if (!snapshot.enabled && write.action !== 'configure') {
              await this.hold(id, disabledIssue)
              break
            }
            if (row.attempted === undefined && !this.canReplay(snapshot, row)) {
              await this.hold(id, { message: 'This entry changed since you edited it.' })
              break
            }
            let revision = row.attempted ?? snapshot.revision
            for (let attempt = 0; attempt < 2; attempt += 1) {
              await this.change(saved => ({ ...saved, queue: saved.queue.map(item => item.write.operation_id === id ? { ...item, attempted: revision } : item) }))
              try {
                snapshot = await fetchJson<Snapshot>(path, { method: 'POST', body: JSON.stringify({ ...write, revision }) })
                await this.saveSnapshot(snapshot, id)
                if (['start', 'historical', 'discard', 'finish', 'merge', 'relink', 'configure'].includes(write.action)) this.onActivityChanged()
                break
              } catch (error) {
                if (!(error instanceof ApiHttpError) || error.status >= 500 || error.status === 401 || error.status === 429) throw error
                if (error.status === 409) {
                  snapshot = await fetchJson<Snapshot>(path)
                  await this.saveSnapshot(snapshot)
                  if (attempt === 0 && revision !== snapshot.revision && this.canReplay(snapshot, row)) {
                    revision = snapshot.revision
                    continue
                  }
                }
                await this.hold(id, { message: errorMessage(error, 'Review this pending change.') })
                break
              }
            }
          }
        } while (this.requested)
      } catch (error) {
        this.publish(errorMessage(error, 'Could not sync Workouts.'))
      } finally { this.syncing = false }
    }
    if (navigator.locks) await navigator.locks.request(this.key + ':sync', sync)
    else await sync()
  }

  private hold(id: string, issue: Issue) {
    return this.change(saved => ({
      ...saved,
      queue: saved.queue.map(row => row.write.operation_id === id ? { ...row, issue } : row),
    }))
  }

  private readWithSnapshot() {
    const disk = this.read()
    return { ...disk, snapshot: disk.snapshot ?? this.saved.snapshot }
  }

  private canReplay(snapshot: Snapshot, row: Pending) {
    const { write } = row
    if (!snapshot.enabled && write.action !== 'configure') return false
    if (write.action === 'start') return write.expected_current === snapshot.current
    if (write.action === 'edit' || write.action === 'delete') {
      if (write.expected_set) {
        const current = snapshot.workouts[write.workout]?.exercises.find(item => item.id === write.exercise)?.sets.find(set => set.id === write.set_id)
        return sameSet(current, write.expected_set)
      }
    }
    if (write.action === 'finish' && snapshot.workouts[write.workout]?.status === 'active') return true
    return sameObservation(row.observed, observed(snapshot, write))
  }
}
