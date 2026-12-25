import { afterEach, expect, it, vi } from 'vitest'
import { ActivityRepository, type ActivitySnapshot, type ActivitySwitchUndo } from './activityRepository'

afterEach(() => { localStorage.clear(); vi.unstubAllGlobals(); vi.restoreAllMocks() })
const type = { id: 1, name: 'Work', created_at: '', updated_at: '' }
const a = { id: 1, task_type_id: 1, task_type: type, task_id: null, task: null, name: 'A', note: 'Keep this', planned_block_id: null, start_at: '2026-09-10T08:00:00Z', end_at: '2026-09-10T10:00:00Z', created_at: '', updated_at: '' }
const b = { ...a, id: 2, name: 'B', start_at: '2026-09-10T11:00:00Z', end_at: null }
const initial: ActivitySnapshot = { protocol: 'activity-online-v1', offline_ready: true, switch_history_ready: true, cursor: 1, server_at: '2026-09-10T14:00:00Z', reporting_timezone: 'UTC', current: b, records: [a, b], task_types: [type] }

async function quickFixture(result: Record<string, unknown>, beforeReply?: () => Promise<void>) {
  const repository = new ActivityRepository(localStorage, work => work())
  const commands: Record<string, unknown>[] = []
  const offers: ActivitySwitchUndo[] = []
  repository.subscribeSwitch(offer => offers.push(offer))
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith('/activity')) return Response.json(initial)
    const body = JSON.parse(String(init?.body))
    if (path.endsWith('/quick-tracking')) {
      expect(body).toMatchObject({ source: 'app', ambient_v1: true, current: { task_type_id: 1, name: 'B' } })
      await beforeReply?.()
      return Response.json({ request_id: body.request_id, action: 'track', task_type_id: 1, task_id: null,
        block_name: 'B', received_at: body.reference_at, effective_at: '2026-09-10T12:00:00Z', timezone: 'UTC', ...result })
    }
    commands.push(body)
    throw new Error('Offline')
  }))
  await repository.refresh()
  return { repository, commands, offers }
}

it('queues the interpreted range with its receipt ID and preserves later activity on Undo', async () => {
  const range = { effective_at: '2026-09-10T10:10:00Z', effective_end: '2026-09-10T10:40:00Z' }
  const { repository, commands, offers } = await quickFixture(range)
  await repository.quickTrack('Work from 10:10 to 10:40')
  expect(commands[0]).toMatchObject({ operation_id: offers[0].operationId, quick_tracking_id: offers[0].operationId,
    kind: 'add', selection_snapshot: true, target_id: null, effective: { mode: 'range', at: range.effective_at, end: range.effective_end } })
  expect(repository.state.snapshot?.records).toHaveLength(3)
  await repository.undoSwitch(offers[0].operationId)
  expect(new ActivityRepository(localStorage, work => work()).state.snapshot?.records).toEqual([a, b])
})

it.each(['10:30', '12:00'])('preserves the running block and Undo when correcting its start to %s', async time => {
  const effective_at = `2026-09-10T${time}:00Z`
  const { repository, commands, offers } = await quickFixture({ timing: 'extract', effective_at })
  await repository.quickTrack(`Started B at ${time}`)
  expect(commands[0]).toMatchObject({ kind: 'edit', target_id: b.id, target_start_at: b.start_at, note: b.note, target_source: 'baseline:2' })
  expect(repository.state.snapshot?.current).toMatchObject({ id: b.id, start_at: effective_at, note: b.note })
  await repository.undoSwitch(offers[0].operationId)
  expect(repository.state.snapshot?.records).toEqual([a, b])
})

it('does not repeat a current activity or overwrite occupied time', async () => {
  const same = await quickFixture({})
  expect(await same.repository.quickTrack('B')).toMatch(/Already tracking/)
  expect(same.commands).toEqual([])
  const overlap = await quickFixture({ effective_end: '2026-09-10T12:30:00Z' })
  await expect(overlap.repository.quickTrack('B for 30 minutes')).rejects.toThrow(/overlaps/)
  expect(overlap.commands).toEqual([])
})

it('does not offer Undo over a later edit received during Quick Tracking sync', async () => {
  const { repository, offers } = await quickFixture({ timing: 'extract' }, async () => {
    const current = { ...b, start_at: '2026-09-10T12:00:00Z', note: 'From another device' }
    const changed = { ...initial, cursor: 3, current, records: [a, current] }
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/activity')) return Response.json(changed)
      const { operation_id } = JSON.parse(String(init?.body))
      return Response.json({ ...changed, acknowledgement: { operation_id, outcome: 'applied' } })
    }))
  })
  expect(await repository.quickTrack('Started B at noon')).toMatch(/Activity changed/)
  expect(repository.state.snapshot?.current?.note).toBe('From another device')
  expect(offers).toEqual([])
})

it('rejects an interpretation if another tab stopped tracking during the request', async () => {
  const { repository, offers } = await quickFixture({ action: 'stop' }, async () => {
    const other = new ActivityRepository(localStorage, work => work())
    await other.command('stop')
  })
  await expect(repository.quickTrack('Stop')).rejects.toThrow(/Activity changed/)
  expect(offers).toEqual([])
})

it('durably restores full records, metadata and gaps offline, including after restart', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(initial))))
  const repository = new ActivityRepository(localStorage, work => work())
  let offer: ActivitySwitchUndo | undefined
  repository.subscribeSwitch(next => { offer = next })
  await repository.refresh()
  vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('Offline') }))
  expect(await repository.command('switch', 1, 'C', false, undefined, { targetId: 2, at: '2026-09-10T09:30:00Z' })).toBe(true)
  await repository.refresh()
  expect(repository.state.snapshot?.records.map(r => [r.name, r.start_at, r.end_at])).toEqual([
    ['A', a.start_at, '2026-09-10T09:30:00.000Z'], ['C', '2026-09-10T09:30:00Z', null],
  ])
  await repository.undoSwitch(offer!.operationId)
  await repository.refresh()
  expect(repository.state.snapshot?.records).toEqual(initial.records)
  const restarted = new ActivityRepository(localStorage, work => work())
  expect(restarted.state.snapshot?.records).toEqual(initial.records)
  expect(restarted.state.pending).toBe(true)
})

it('does not consume Undo or change recording when durable storage fails', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(initial))))
  const repository = new ActivityRepository(localStorage, work => work())
  let offer: ActivitySwitchUndo | undefined
  repository.subscribeSwitch(next => { offer = next })
  await repository.refresh()
  vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('Offline') }))
  await repository.command('switch', 1, 'C'); await repository.refresh()
  const save = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Disk full') })
  await expect(repository.undoSwitch(offer!.operationId)).rejects.toThrow('storage failed')
  expect(repository.state.snapshot?.current?.name).toBe('C')
  save.mockRestore()
  await repository.undoSwitch(offer!.operationId)
  expect(repository.state.snapshot?.current?.name).toBe('B')
})

it('invalidates an earlier Undo after another switch and keeps Stop bounds', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(initial))))
  const repository = new ActivityRepository(localStorage, work => work())
  const offers: ActivitySwitchUndo[] = []
  repository.subscribeSwitch(offer => offers.push(offer))
  await repository.refresh()
  vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('Offline') }))
  expect(await repository.command('stop', undefined, undefined, false, undefined, { targetId: 2, at: '2026-09-10T09:00:00Z' })).toBe(false)
  await repository.command('switch', 1, 'C'); await repository.refresh()
  await repository.command('switch', 1, 'D'); await repository.refresh()
  await expect(repository.undoSwitch(offers[0].operationId)).rejects.toThrow('no longer available')
  expect(repository.state.snapshot?.current?.name).toBe('D')
})

it('starts from an earlier instant when the server supports it, reporting the operation and its Undo', async () => {
  const idle: ActivitySnapshot = { ...initial, start_history_ready: true, current: null, records: [a] }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(idle))))
  const repository = new ActivityRepository(localStorage, work => work())
  const offers: ActivitySwitchUndo[] = [], undone: string[] = []
  repository.subscribeSwitch(offer => offers.push(offer))
  repository.subscribeUndone(id => undone.push(id))
  await repository.refresh()
  vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('Offline') }))
  let operation = ''
  expect(await repository.command('start', 1, 'C', false, undefined, { at: '2026-09-10T10:30:00Z', targetId: null }, id => { operation = id })).toBe(true)
  await repository.refresh()
  expect(repository.state.snapshot?.current).toMatchObject({ name: 'C', start_at: '2026-09-10T10:30:00Z' })
  expect(repository.state.snapshot?.provenance?.[repository.state.snapshot.current!.id]).toBe(operation)
  expect(offers.map(o => o.operationId)).toEqual([operation])
  await repository.undoSwitch(operation)
  expect(undone).toEqual([operation])
  expect(repository.state.snapshot?.current).toBeNull()
})

it('rejects an earlier Start when the server cannot start from an earlier time', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ...initial, start_history_ready: false, current: null, records: [a] }))))
  const repository = new ActivityRepository(localStorage, work => work())
  await repository.refresh()
  expect(await repository.command('start', 1, 'C', false, undefined, { at: '2026-09-10T10:30:00Z', targetId: null })).toBe(false)
  expect(repository.state.error).toMatch('Choose a valid time')
})

it('checks a correction against the latest local journal before saving', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(initial))))
  const first = new ActivityRepository(localStorage, work => work())
  const second = new ActivityRepository(localStorage, work => work())
  await first.refresh()
  await second.refresh()
  vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('Offline') }))
  expect(await first.correct('edit', a.id, { name: 'Changed in another tab' })).toBe(true)
  expect(await second.correct('delete', a.id, {}, {
    guard: snapshot => snapshot.records.some(row => row.id === a.id && row.name === a.name),
  })).toBe(false)
  expect(second.state.error).toContain('reviewed activity or Planned Block changed')
  expect(second.state.snapshot?.records.find(row => row.id === a.id)?.name).toBe('Changed in another tab')
})

it.each([
  [{ assistant: true }, 'Use Assistant for this request. No activity was recorded.'],
  [{ clarification: true, message: 'Which activity?' }, 'Which activity?'],
  [{ message: 'No tracking change requested.' }, 'No tracking change requested.'],
] as const)('keeps non-tracking Ambient results out of the journal (%j)', async (result, feedback) => {
  const { repository, commands, offers } = await quickFixture({ action: null, ...result })
  expect(await repository.quickTrack('What am I tracking?')).toBe(feedback)
  expect(commands).toEqual([])
  expect(offers).toEqual([])
  expect(repository.state.snapshot?.records).toEqual(initial.records)
})

it.each(['Work', 'unspecified'])('offers a type-only correction for synced Quick starts (%s)', async name => {
  const repository = new ActivityRepository(localStorage, work => work())
  const selected = { ...type, name }
  const meals = { ...type, id: 3, name: 'Meals' }
  const offers: ActivitySwitchUndo[] = []
  repository.subscribeSwitch(value => offers.push(value))
  let snapshot: ActivitySnapshot = { ...initial, records: [], current: null, task_types: [selected, meals] }
  const writes: string[] = []
  const operation = crypto.randomUUID()
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith('/activity')) return Response.json(snapshot)
    const body = JSON.parse(String(init?.body))
    if (path.endsWith('/quick-tracking')) return Response.json({ request_id: body.request_id,
      action: 'track', task_type_id: 1, block_name: 'Lunch', task_id: null, received_at: body.reference_at,
      effective_at: body.reference_at, timezone: 'UTC' })
    writes.push(path)
    if (path.endsWith('/activity/commands')) {
      const current = { ...b, name: 'Lunch', note: null, task_type: selected, start_at: body.effective.at }
      snapshot = { ...snapshot, cursor: 2, current, records: [current], provenance: { 2: body.operation_id },
        acknowledgement: { operation_id: body.operation_id, outcome: 'applied' } }
      return Response.json(snapshot)
    }
    expect(path).toContain('/quick-tracking/' + offers[0].operationId + '/type')
    expect(body).toEqual({ operation_id: operation, task_type_id: 3, task_type_name: 'Meals' })
    const record = { ...snapshot.current!, task_type_id: 3, task_type: meals }
    snapshot = { ...snapshot, cursor: 3, records: [record], current: record }
    return Response.json({ record })
  }))
  await repository.refresh()
  expect(await repository.quickTrack('Lunch')).toBeNull()
  expect(offers[0].quickLabel).toBe(name === 'Work' ? 'Tracking · Work' : 'Tracking · No Task Type')
  expect(offers[0].quickType).toEqual(selected)
  const start = snapshot.current?.start_at
  await repository.changeQuickType(offers[0].operationId, operation, meals)
  expect(repository.state.snapshot?.current).toMatchObject({ name: 'Lunch', task_type_id: 3, start_at: start })
  await expect(repository.undoSwitch(offers[0].operationId)).rejects.toThrow('Undo is no longer available')
  expect(writes).toHaveLength(2)
})
