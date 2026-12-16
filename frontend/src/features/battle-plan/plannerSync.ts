import { partitionName } from '../auth/plannerPartition'
import type { BattleTask, BattleTaskList, Project, TaskType } from '../../lib/api/types'
import { apiResponse } from '../../lib/api/client'
import { plannerKey, plannerSession } from '../../lib/plannerSession'
import type { AccountSession } from '../auth/stagingAuth'

type Receipt = { operation_id: string; revision: number; task_id: number }
type Edit = {
  operation_id: string
  local: number
  title: string
  expected_title: string | null
  created: string
  rejected?: boolean
  receipt?: Receipt
}
type Snapshot = { revision: number; tasks: BattleTaskList; projects: Project[]; task_types: TaskType[] }
type State = {
  admissions?: boolean
  snapshot?: Snapshot
  edits: Edit[]
  ids: Record<number, number>
  next: number
}
const initial = (): State => ({ edits: [], ids: {}, next: -1 })
const serverId = (state: State, local: number) => local > 0 ? local : state.ids[local]
const base = '/sync/battle-plan'
const paused = 'Local edits are paused. Saved changes will keep syncing.'
const pending = 'Wait for Battle Plan changes to sync or review them first.'

export function project(state: State) {
  if (!state.snapshot) return
  const { tasks } = state.snapshot
  const rows = new Map(tasks.items.map(task => [task.id, task]))
  for (const edit of state.edits) {
    if (edit.rejected) continue
    const id = serverId(state, edit.local) ?? edit.local
    const task = rows.get(id)
    if (task) rows.set(id, { ...task, title: edit.title })
    else if (edit.expected_title === null) rows.set(id, {
      id, title: edit.title, status: 'open', description: '', position: rows.size,
      ready_to_plan: false, is_blocked: false, parent_id: null, project_id: null,
      project: null, task_type: null, task_type_id: null, urgency: null, importance: null,
      deadline_at: null, deadline_date: null, reminder_at: null, reminder_delivered_at: null,
      reminder_skipped_at: null, archived_at: null, deleted_at: null, overdue: false,
      created_at: edit.created, updated_at: edit.created, subtasks: [], planned_dates: [],
    })
  }
  return { ...state.snapshot, tasks: { ...tasks, items: [...rows.values()] } }
}

export function reconcile(state: State, receipts: Receipt[]) {
  const byId = new Map(receipts.map(r => [r.operation_id, r]))
  state.edits = state.edits.filter(edit => {
    const receipt = byId.get(edit.operation_id) ?? edit.receipt
    if (!receipt) return true
    if (edit.receipt && edit.receipt.revision !== receipt.revision) throw Error('Conflicting sync receipts')
    const known = serverId(state, edit.local)
    if (!Number.isSafeInteger(receipt.task_id) || !Number.isSafeInteger(receipt.revision) ||
        receipt.revision < 0 || receipt.task_id <= 0 || (known != null && known !== receipt.task_id) ||
        (known == null && edit.expected_title !== null) || edit.rejected) throw Error('Unexpected sync receipt')
    if (edit.local < 0) state.ids[edit.local] = receipt.task_id
    edit.receipt = receipt
    return receipt.revision > (state.snapshot?.revision ?? -1)
  })
}

function openDatabase(name: string) {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(name, 2)
    request.onupgradeneeded = event => {
      if (event.oldVersion === 0) request.result.createObjectStore('planner')
      else {
        const store = request.transaction!.objectStore('planner')
        const read = store.get('active')
        read.onsuccess = () => {
          if (!read.result) return
          const { snapshot, ...queue } = read.result as State
          if (snapshot) store.put(snapshot, 'snapshot')
          store.put(queue, 'active')
        }
      }
    }
    request.onerror = () => reject(request.error)
    request.onsuccess = () => {
      request.result.onversionchange = () => request.result.close()
      resolve(request.result)
    }
  })
}

class PlannerSync {
  private session: AccountSession
  private name: string
  private db: Promise<IDBDatabase>
  private channel: BroadcastChannel
  private listeners = new Set<() => void>()
  private state = initial()
  private issue = ''
  private view = this.render()
  private pull?: AbortController
  private sending = false
  private retryAt = new Map<string, { at: number; attempts: number }>()
  private deliveryTimer?: number
  private timer?: number
  private failures = 0

  constructor(session: AccountSession) {
    this.session = session
    this.name = partitionName(session.accountId)
    this.db = openDatabase(this.name)
    this.channel = new BroadcastChannel(this.name)
    this.channel.onmessage = () => this.reload()
    const { signal } = session
    signal.addEventListener('abort', () => {
      this.pull?.abort()
      clearTimeout(this.timer)
      clearTimeout(this.deliveryTimer)
      this.channel.close()
      this.state = initial()
      this.publish()
      void this.db.then(db => {
        if (signal.reason !== 'unavailable') db.transaction('planner', 'readwrite').objectStore('planner').clear()
        db.close()
      }).catch(() => {})
    }, { once: true })
    document.addEventListener('visibilitychange', this.retry, { signal })
    window.addEventListener('online', this.retry, { signal })
    void this.reload().then(this.retry)
  }

  private render() {
    return { data: project(this.state), ids: this.state.ids, issue: this.issue,
      conflicts: this.state.edits.filter(edit => edit.rejected), edits: this.state.edits }
  }
  private publish() {
    this.view = this.render()
    this.listeners.forEach(listener => listener())
  }
  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }
  current = () => this.view

  // One read-modify-write transaction across tabs. Publish only after strict commit.
  private async transaction(change?: (state: State) => void) {
    const db = await this.db
    const { signal } = this.session
    signal.throwIfAborted()
    return new Promise<State>((resolve, reject) => {
      const tx = db.transaction('planner', change ? 'readwrite' : 'readonly', { durability: 'strict' })
      const store = tx.objectStore('planner')
      const snapshot = store.get('snapshot')
      const read = store.get('active')
      let state: State
      read.onsuccess = () => {
        try {
          signal.throwIfAborted()
          state = read.result ?? initial()
          state.snapshot = snapshot.result
          if (change) {
            change(state)
            const { snapshot: confirmed, ...queue } = state
            if (confirmed !== snapshot.result) store.put(confirmed, 'snapshot')
            store.put(queue, 'active')
          }
        } catch (error) { tx.abort(); reject(error) }
      }
      tx.onabort = () => reject(new Error('Could not save on this device. Keep your edit and retry.'))
      tx.oncomplete = () => {
        if (signal.aborted) return reject(signal.reason)
        this.state = state
        this.publish()
        if (change) this.channel.postMessage('changed')
        resolve(state)
      }
    })
  }
  private async reload() {
    try { await this.transaction(); void this.deliver() }
    catch { this.issue = 'Could not read Battle Plan storage on this device.'; this.publish() }
  }
  async withDrainedQueue<T>(action: () => T) {
    return navigator.locks.request(this.name, async () => {
      if ((await this.transaction()).edits.length) throw Error(pending)
      return action()
    })
  }
  async leave(action: () => Promise<void>) {
    return navigator.locks.request(this.name, async () => {
      let unresolved = true
      try { unresolved = (await this.transaction()).edits.length > 0 } catch {
        if (!confirm('Storage is unavailable. Sign out and erase this browser’s Battle Plan changes?')) return
        unresolved = false
      }
      if (unresolved && !confirm('Discard saved Battle Plan changes on this device and sign out? Cancel to sync or review first.')) return
      await action()
    })
  }
  async enqueue(title: string, task?: BattleTask, expected = task?.title) {
    if (import.meta.env.VITE_BATTLE_PLAN_WRITES !== '1') throw Error(paused)
    if (!title.trim() || [...title].length > 500 || title.includes('\0')) throw Error('Enter a title of 1 to 500 characters.')
    await navigator.locks.request(this.name, async () => {
      const key = plannerKey('timebox.assistant.task-submissions.v1:' + (import.meta.env.VITE_API_BASE_URL ?? '/api'))
      if (JSON.parse(localStorage.getItem(key) ?? '[]').some((r: {resolved: boolean}) => !r.resolved))
        throw Error('Check the pending Assistant Task result before editing.')
      await this.transaction(state => {
        if (!state.admissions) throw Error(paused)
        if (!state.snapshot || state.edits.length >= 4096) throw Error(pending)
        const local = task ? Number(Object.keys(state.ids).find(k => state.ids[+k] === task.id) ?? task.id) : state.next--
        if (task && (state.edits.some(e => e.local === local && e.rejected) ||
            project(state)?.tasks.items.find(row => row.id === (serverId(state, local) ?? local))?.title !== expected))
          throw Error('The title changed. Reopen the Task to review it.')
        state.edits.push({ local, operation_id: crypto.randomUUID(), title: title.trim(),
          expected_title: expected ?? null, created: new Date().toISOString() })
      })
    })
    void this.deliver()
  }
  discard = async (local: number) => {
    await this.transaction(state => { state.edits = state.edits.filter(e => !e.rejected || e.local !== local) })
  }
  retry = () => {
    this.retryAt.clear()
    this.pull?.abort()
    clearTimeout(this.timer)
    if (document.hidden || this.session.signal.aborted) return
    void this.deliver()
    void this.refresh(true)
  }
  private async refresh(force = false) {
    if (document.hidden || this.session.signal.aborted) return
    clearTimeout(this.timer)
    this.pull?.abort()
    const controller = this.pull = new AbortController()
    const { signal } = controller
    let wait = 0
    try {
      const revision = force ? null : this.state.snapshot?.revision ?? null
      const operations = this.state.edits.filter(e => !e.receipt && !e.rejected).map(e => e.operation_id)
      const response = await apiResponse(base + '/snapshot', {
        method: 'POST', body: JSON.stringify({ revision, operations }), signal,
      })
      if (response.status === 410 || response.status === 409) {
        if (revision !== null) return void this.refresh(true)
      }
      if (!response.ok) throw Error()
      const reply: Snapshot & { receipts: Receipt[]; writes_enabled: boolean } = await response.json()
      signal.throwIfAborted()
      if (!Number.isSafeInteger(reply.revision) || reply.revision < 0 ||
          reply.receipts.some(receipt => receipt.revision > reply.revision)) throw Error('Invalid Battle Plan checkpoint')
      if (!this.retryAt.size) this.issue = ''
      if (reply.tasks || reply.receipts.length || this.state.admissions !== reply.writes_enabled) await this.transaction(state => {
        if (reply.revision < (state.snapshot?.revision ?? -1)) return
        if (reply.tasks && state.edits.some(e => e.expected_title === null && !e.receipt && !e.rejected && !operations.includes(e.operation_id)))
          throw Error('Refresh requires the new create identity')
        state.admissions = reply.writes_enabled === true
        if (reply.tasks) state.snapshot = { revision: reply.revision, tasks: reply.tasks,
          projects: reply.projects, task_types: reply.task_types }
        if (state.snapshot?.revision !== reply.revision) throw Error()
        reconcile(state, reply.receipts)
      })
      signal.throwIfAborted()
      if (!reply.tasks && !reply.receipts.length) this.publish()
      void this.deliver()
      const changed = await apiResponse(base + '/changes?revision=' + reply.revision, { signal }, 20_000)
      if (!changed.ok) throw Error()
      this.failures = 0
    } catch {
      if (signal.aborted || this.session.signal.aborted) return
      this.issue = 'Battle Plan could not sync. Saved changes will retry.'
      this.publish()
      wait = Math.min(30000, 1000 * 2 ** this.failures++) + Math.random() * 500
    }
    if (!signal.aborted) this.timer = window.setTimeout(() => void this.refresh(), wait)
  }

  private async deliver() {
    if (this.sending || document.hidden || this.session.signal.aborted) return
    this.sending = true
    try {
      await navigator.locks.request(this.name + ':upload', { ifAvailable: true }, async lock => {
        if (!lock || !this.state.edits.some(e => !e.receipt && !e.rejected)) return
        await this.transaction()
        await this.sendQueue()
      })
    } catch {
      this.issue = 'Could not access saved Battle Plan changes. Retry sync.'
      this.publish()
    } finally {
      this.sending = false
      clearTimeout(this.deliveryTimer)
      const active = new Set(this.state.edits.filter(e => !e.receipt && !e.rejected).map(e => e.operation_id))
      for (const key of this.retryAt.keys()) if (!active.has(key)) this.retryAt.delete(key)
      if (active.size && !document.hidden && !this.session.signal.aborted) {
        const next = Math.min(...Array.from(this.retryAt.values(), r => r.at))
        this.deliveryTimer = window.setTimeout(() => void this.reload(), Number.isFinite(next) ? Math.max(100, next - Date.now()) : 3000)
      }
    }
  }

  private async sendQueue() {
    while (!document.hidden && !this.session.signal.aborted) {
      const state = this.state
      const seen = new Set<number>()
      const edit = state.edits.find(e => {
        if (e.receipt || seen.has(e.local)) return false
        seen.add(e.local)
        return !e.rejected && (this.retryAt.get(e.operation_id)?.at ?? 0) <= Date.now()
      })
      if (!edit) break
      const { operation_id, title, expected_title, local } = edit
      const task_id = expected_title === null ? null : serverId(state, local)
      if (task_id === undefined) throw Error()
      try {
        const response = await apiResponse(base + '/commands', {
          method: 'POST', body: JSON.stringify({ operation_id, title, expected_title, task_id }),
        })
        if (response.status === 409 || response.status === 422) {
          await this.transaction(s => {
            if (s.edits.some(e => e.operation_id === operation_id && !e.receipt))
              for (const e of s.edits) if (e.local === local && !e.receipt) e.rejected = true
          })
        } else {
          if (!response.ok) throw Error()
          const receipt: Receipt = await response.json()
          if (receipt.operation_id !== operation_id) throw Error()
          await this.transaction(s => reconcile(s, [receipt]))
        }
        this.retryAt.delete(operation_id)
        void this.refresh()
      } catch {
        const attempts = (this.retryAt.get(operation_id)?.attempts ?? 0) + 1
        this.retryAt.set(operation_id, { attempts, at: Date.now() + Math.min(30000, 1000 * 2 ** attempts) + Math.random() * 500 })
        this.issue = 'Changes are saved on this device. Sync will retry.'
        this.publish()
      }
    }
  }
}

export const plannerSync = import.meta.env.MODE === 'multi-user' && import.meta.env.VITE_BATTLE_PLAN_SYNC === '1'
  ? new PlannerSync(plannerSession()!) : undefined
