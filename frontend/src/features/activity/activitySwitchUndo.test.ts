import { afterEach, expect, it, vi } from 'vitest'
import { ActivityRepository, type ActivitySnapshot, type ActivitySwitchUndo } from './activityRepository'

afterEach(() => { localStorage.clear(); vi.unstubAllGlobals(); vi.restoreAllMocks() })
const type = { id: 1, name: 'Work', created_at: '', updated_at: '' }
const a = { id: 1, task_type_id: 1, task_type: type, task_id: null, task: null, name: 'A', note: 'Keep this', planned_block_id: null, start_at: '2026-09-10T08:00:00Z', end_at: '2026-09-10T10:00:00Z', created_at: '', updated_at: '' }
const b = { ...a, id: 2, name: 'B', start_at: '2026-09-10T11:00:00Z', end_at: null }
const initial: ActivitySnapshot = { protocol: 'activity-online-v1', offline_ready: true, switch_history_ready: true, cursor: 1, server_at: '2026-09-10T14:00:00Z', reporting_timezone: 'UTC', current: b, records: [a, b], task_types: [type] }

it.each([
  ['edit', '422'], ['edit', 'conflict'], ['undo_switch', '422'], ['undo_switch', 'conflict'],
  ['edit', 'unlink'], ['delete', 'unlink'],
] as const)('keeps a rejected %s for review and retries only the independent Stop after %s', async (kind, rejection) => {
  const yesterday = { ...a, id: 3, note: null, start_at: '2026-09-09T08:00:00Z', end_at: '2026-09-09T09:00:00Z' }
  const end = '2026-09-10T13:04:05.123456Z'
  let server: ActivitySnapshot = { ...initial, check_in: { enabled: true, threshold_minutes: 60, generation: 'active',
    rearm: 0, armed_at: b.start_at, question: null } }
  const linked = { ...a, task_id: 17, planned_block_id: 31 }
  if (rejection === 'unlink') server.records = [linked, b]
  let online = true
  const sent: Record<string, unknown>[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (!online) throw new Error('Offline')
    if (!init?.method) return Response.json(server)
    const command = JSON.parse(String(init.body))
    const { operation_id } = command
    if (path.endsWith('/quick-tracking')) return Response.json({
      request_id: command.request_id, received_at: command.reference_at, action: 'track', task_type_id: 1,
      task_id: null, block_name: yesterday.name, timezone: 'UTC', effective_at: yesterday.start_at, effective_end: yesterday.end_at,
    })
    if (command.kind === 'add') {
      server = { ...initial, cursor: 2, records: [yesterday, a, b], provenance: { 3: operation_id } }
    } else {
      sent.push(command)
      if (command.kind === kind) {
        if (rejection === '422') return Response.json({ detail: 'Change rejected' }, { status: 422 })
        return Response.json({ ...server, acknowledgement: { operation_id, outcome: 'conflict' } })
      }
      if (server.current) {
        server = { ...server, cursor: server.cursor + 1, current: null,
          records: [...server.records.slice(0, -1), { ...b, end_at: command.effective.at }] }
        throw new Error('Lost Stop acknowledgement')
      }
    }
    return Response.json({ ...server, acknowledgement: { operation_id, outcome: 'applied' } })
  }))
  const open = () => new ActivityRepository(localStorage, work => work())
  const repo = open()
  await repo.refresh()
  if (kind === 'undo_switch') {
    const offers: ActivitySwitchUndo[] = []
    repo.subscribeSwitch(offer => offers.push(offer))
    await repo.quickTrack('Yesterday from 8 to 9')
    online = false
    await repo.undoSwitch(offers[0].operationId)
    server = { ...server, cursor: 3, records: [{ ...yesterday, name: 'Renamed' }, a, b] }
  } else if (rejection === 'unlink') {
    online = false
    const options = { guard: () => true, expectedRecording: linked }
    const patch = kind === 'delete' ? {} : { note: 'Review my note' }
    expect(await repo.correct(kind, a.id, patch, options)).toBe(true)
    server = { ...server, cursor: 2, records: [a, b] }
  } else {
    online = false
    expect(await repo.correct('edit', a.id, { note: 'Review my note' })).toBe(true)
    if (rejection === 'conflict') expect(await repo.checkIn({ action: 'observe' })).toBeTruthy()
  }
  await repo.refresh()
  expect(await repo.command('stop', undefined, undefined, false, undefined, { at: end, targetId: b.id })).toBe(true)
  await repo.refresh()
  const queued = JSON.parse(localStorage.getItem(localStorage.key(0)!)!).outbox
  const failed = queued[0], stop = queued.at(-1)
  if (kind === 'undo_switch') expect(stop).toMatchObject({ predecessor_id: failed.operation_id, target_id: null })
  if (rejection === 'unlink') {
    expect(failed.expected_recording).toMatchObject({ task_id: 17, planned_block_id: 31 })
    for (const key of ['task_id', 'planned_block_id', 'task_type_id', 'name']) expect(failed).not.toHaveProperty(key)
  }
  online = true
  const retry = open()
  await retry.retry()
  expect(sent).toEqual([failed, { ...stop, target_id: b.id, predecessor_id: undefined, stop_if_unchanged: true }])
  expect(retry.state.pending).toBe(true)
  expect(retry.state.snapshot?.current).toBeNull()
  expect(JSON.parse(retry.recoveryData())).toEqual(queued.slice(0, -1))
  const restored = open()
  await restored.retry()
  await restored.refresh()
  expect(sent).toEqual([failed, sent[1], sent[1]])
  expect(restored.state.pending).toBe(false)
  expect(restored.state.snapshot?.records.at(-1)).toEqual({ ...b, end_at: end })
  if (rejection === 'unlink') expect(restored.state.snapshot?.records[0]).toEqual(a)
  expect(JSON.parse(open().recoveryData())).toEqual(queued.slice(0, -1))
})

it.each(['switch', 'running edit', 'live Undo', 'remote Stop', 'remote Switch', 'remote start correction'])(
  'does not detach or retarget a Stop after a %s', async scenario => {
    const { repository, offers } = await quickFixture({})
    await repository.correct('edit', a.id, { note: 'Rejected' })
    if (scenario === 'switch') await repository.command('switch', 1, 'Lunch')
    if (scenario === 'running edit') {
      await repository.correct('edit', b.id, { start_at: '2026-09-10T10:30:00Z' }, { allowRunningEdit: true, guard: () => true })
    }
    if (scenario === 'live Undo') {
      await repository.command('switch', 1, 'Lunch')
      await repository.undoSwitch(offers[0].operationId)
    }
    await repository.command('stop')
    await repository.refresh()
    const queued = JSON.parse(localStorage.getItem(localStorage.key(0)!)!).outbox
    expect(queued.at(-1).kind).toBe('stop')
    const current = scenario === 'remote Stop' ? null : scenario === 'remote Switch' ? { ...b, id: 4 }
      : scenario === 'remote start correction' ? { ...b, start_at: '2026-09-10T10:55:00Z' } : b
    const post = vi.fn(async () => Response.json({ ...initial, cursor: 2, current, records: current ? [a, current] : [a],
      acknowledgement: { operation_id: queued[0].operation_id, outcome: 'conflict' } }))
    vi.stubGlobal('fetch', post)
    await repository.retry()
    expect(post).toHaveBeenCalledTimes(1)
    expect(repository.state.snapshot?.current).toEqual(current)
    expect(JSON.parse(repository.recoveryData())).toEqual(queued)
  },
)

it('refreshes a changed timer and keeps both commands for review when the guarded Stop also gets a 422', async () => {
  const { repository } = await quickFixture({})
  await repository.correct('edit', a.id, { note: 'Rejected' })
  await repository.command('stop')
  await repository.refresh()
  const [edit, stop] = JSON.parse(localStorage.getItem(localStorage.key(0)!)!).outbox
  const current = { ...b, start_at: '2026-09-10T10:55:00Z' }
  const sent: unknown[] = []
  vi.stubGlobal('fetch', vi.fn(async (_path: string, init?: RequestInit) => {
    if (!init?.method) return Response.json({ ...initial, cursor: 2, current, records: [a, current] })
    sent.push(JSON.parse(String(init.body)))
    return Response.json({ detail: 'Changed' }, { status: 422 })
  }))
  await repository.retry()
  expect(repository.state.snapshot?.current).toEqual(current)
  const reopened = new ActivityRepository(localStorage, work => work())
  await reopened.retry()
  expect(sent).toEqual([edit, { ...stop, stop_if_unchanged: true }])
  expect(JSON.parse(reopened.recoveryData())).toEqual(sent)
  expect(reopened.state.pending).toBe(false)
})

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
  expect(commands[0]).not.toHaveProperty('quick_journaled_at')
  expect(repository.state.snapshot?.records).toHaveLength(3)
  await repository.undoSwitch(offers[0].operationId)
  expect(new ActivityRepository(localStorage, work => work()).state.snapshot?.records).toEqual([a, b])
})

it.each(['10:30', '12:00'])('preserves the running block and Undo when correcting its start to %s', async time => {
  const effective_at = `2026-09-10T${time}:00Z`
  const { repository, commands, offers } = await quickFixture({ timing: 'extract', effective_at })
  await repository.quickTrack(`Started B at ${time}`)
  expect(commands[0]).toMatchObject({ kind: 'edit', target_id: b.id, target_start_at: b.start_at, note: b.note, target_source: 'baseline:2' })
  expect(commands[0]).not.toHaveProperty('quick_journaled_at')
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
    let applied = false
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/activity')) return Response.json(applied ? changed : initial)
      applied = true
      const { operation_id } = JSON.parse(String(init?.body))
      return Response.json({ ...changed, acknowledgement: { operation_id, outcome: 'applied' } })
    }))
  })
  expect(await repository.quickTrack('Started B at noon')).toMatch(/Activity changed/)
  expect(repository.state.snapshot?.current?.note).toBe('From another device')
  expect(offers).toEqual([])
})

it.each([['switch', 'Stop'], ['switch', 'Switch'], ['stop', 'Stop'], ['stop', 'Switch']])(
  'checks the server before a delayed Quick %s and preserves a different profile’s %s', async (action, later) => {
    const ended = { ...b, end_at: '2026-09-10T14:00:02.123456Z' }
    const current = later === 'Stop' ? null : { ...b, id: 3, name: 'Later', start_at: ended.end_at }
    const saved = { ...initial, cursor: 2, current, records: current ? [a, ended, current] : [a, ended] }
    const afterReply = vi.fn(async () => Response.json(saved))
    const { repository, offers } = await quickFixture({
      action: action === 'stop' ? 'stop' : 'track', block_name: action === 'stop' ? null : 'Early',
      effective_at: initial.server_at,
    }, async () => { vi.stubGlobal('fetch', afterReply) })
    await expect(repository.quickTrack(action)).rejects.toThrow(/Activity changed/)
    expect(afterReply).toHaveBeenCalledTimes(1)
    expect(afterReply).toHaveBeenCalledWith('/api/activity', expect.anything())
    expect(repository.state.snapshot?.current).toEqual(current)
    expect(new ActivityRepository(localStorage).state.snapshot?.records).toEqual(saved.records)
    expect(repository.state.pending).toBe(false)
    expect(offers).toEqual([])
  },
)

it('keeps the Quick submission clock, cursor and calibration through a refresh and offline redelivery', async () => {
  const repository = new ActivityRepository(localStorage, work => work())
  let snapshot = initial
  let reference: string | undefined
  const writes: Record<string, unknown>[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith('/activity')) return Response.json(snapshot)
    const body = JSON.parse(String(init?.body))
    if (path.endsWith('/quick-tracking')) {
      reference = body.reference_at
      snapshot = { ...initial, cursor: 2, server_at: '2026-09-10T14:00:08Z', records: [{ ...a, name: 'Renamed' }, b] }
      await repository.refresh()
      return Response.json({ request_id: body.request_id, action: 'track', task_type_id: 1, task_id: null,
        block_name: 'Early', received_at: reference, effective_at: '2026-09-10T13:50:00Z', timezone: 'UTC' })
    }
    writes.push(body)
    throw new Error('Offline')
  }))
  await repository.refresh()
  await repository.quickTrack('Started Early ten minutes ago')
  expect(writes[0]).toMatchObject({ kind: 'switch', action_at: reference, base_cursor: initial.cursor,
    calibration: { server_at: initial.server_at }, effective: { at: '2026-09-10T13:50:00Z' } })
  expect(Date.parse(String(writes[0].quick_journaled_at))).toBeGreaterThanOrEqual(Date.parse(snapshot.server_at))
  const reopened = new ActivityRepository(localStorage, work => work())
  await reopened.retry()
  expect(writes).toEqual([writes[0], writes[0]])
  expect(reopened.state.snapshot?.current?.name).toBe('Early')
  expect(reopened.state.snapshot?.records[0].name).toBe('Renamed')
})

it('journals a live result when the connection drops after interpretation', async () => {
  const { repository, offers } = await quickFixture({ block_name: 'Early' }, async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('Offline') }))
  })
  await repository.quickTrack('Early')
  expect(repository.state.offline).toBe(true)
  expect(offers[0].quickLabel).toContain('Pending sync')
  expect(offers[0].quickType).toBeUndefined()
  const reopened = new ActivityRepository(localStorage, work => work())
  expect(reopened.state.pending).toBe(true)
  expect(reopened.state.snapshot?.current?.name).toBe('Early')
})

it('uses the returned timeline if another device switches after the preflight read', async () => {
  const current = { ...b, id: 3, name: 'Later', start_at: '2026-09-10T14:00:02Z' }
  const saved = { ...initial, cursor: 3, current, records: [a, { ...b, end_at: current.start_at }, current] }
  const { repository, offers } = await quickFixture({ action: 'stop', task_type_id: null, block_name: null }, async () => {
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/activity')) return Response.json(initial)
      const { operation_id } = JSON.parse(String(init?.body))
      return Response.json({ ...saved, acknowledgement: { operation_id, outcome: 'conflict' } })
    }))
  })
  await expect(repository.quickTrack('Stop')).rejects.toThrow(/Check Day/)
  expect(offers).toEqual([])
  const reopened = new ActivityRepository(localStorage)
  expect(reopened.state.snapshot?.records).toEqual(saved.records)
  expect(reopened.state.pending).toBe(false)
  expect(JSON.parse(reopened.recoveryData())).toMatchObject([{ kind: 'stop', target_id: b.id }])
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
    expect(body).toEqual({ operation_id: expect.any(String), task_type_id: 3, task_type_name: 'Meals' })
    const record = { ...snapshot.current!, task_type_id: 3, task_type: meals }
    snapshot = { ...snapshot, cursor: 3, records: [record], current: record }
    return Response.json({ record })
  }))
  await repository.refresh()
  expect(await repository.quickTrack('Lunch')).toBeNull()
  expect(offers[0].quickLabel).toBe(name === 'Work' ? 'Tracking · Work' : 'Tracking · No Task Type')
  expect(offers[0].quickType).toEqual(selected)
  const start = snapshot.current?.start_at
  await repository.changeQuickType(offers[0].operationId, meals)
  expect(repository.state.snapshot?.current).toMatchObject({ name: 'Lunch', task_type_id: 3, start_at: start })
  await expect(repository.undoSwitch(offers[0].operationId)).rejects.toThrow('Undo is no longer available')
  expect(writes).toHaveLength(2)
})

async function typeChange() {
  const reading = { ...type, id: 3, name: 'Reading' }
  const meals = { ...type, id: 4, name: 'Meals' }
  const server = {
    snapshot: { ...initial, records: [], current: null, task_types: [type, reading, meals] } as ActivitySnapshot,
    online: true, deliver: true, reply: true, commands: [] as string[], types: [] as Record<string, unknown>[],
  }
  const retype = (choice: typeof type) => {
    const current = { ...server.snapshot.current!, task_type_id: choice.id, task_type: choice }
    server.snapshot = { ...server.snapshot, cursor: server.snapshot.cursor + 1, current, records: [current] }
  }
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (!server.online) throw new TypeError('Failed to fetch')
    if (path.endsWith('/activity')) return Response.json(server.snapshot)
    const body = JSON.parse(String(init?.body))
    if (path.endsWith('/quick-tracking')) return Response.json({ request_id: body.request_id,
      action: 'track', task_type_id: 1, block_name: null, task_id: null, received_at: body.reference_at,
      effective_at: body.reference_at, timezone: 'UTC' })
    if (path.endsWith('/activity/commands')) {
      server.commands.push(body.kind)
      if (body.kind === 'undo_switch' && server.snapshot.current?.task_type_id !== 1) {
        return Response.json({ detail: 'The affected activity changed' }, { status: 422 })
      }
      const current = body.kind === 'undo_switch' ? null : { ...b, name: null, note: null, start_at: body.effective.at }
      server.snapshot = { ...server.snapshot, cursor: server.snapshot.cursor + 1, current, records: current ? [current] : [],
        provenance: { 2: body.operation_id } }
      return Response.json({ ...server.snapshot, acknowledgement: { operation_id: body.operation_id, outcome: 'applied' } })
    }
    server.types.push(body)
    if (server.deliver) retype([type, reading, meals].find(choice => choice.id === body.task_type_id)!)
    if (!server.reply) throw new TypeError('Failed to fetch')
    return Response.json({ record: server.snapshot.current })
  }))
  const repository = new ActivityRepository(localStorage, work => work())
  const offers: ActivitySwitchUndo[] = []
  repository.subscribeSwitch(value => offers.push(value))
  await repository.refresh()
  expect(await repository.quickTrack('Work')).toBeNull()
  return { repository, server, id: offers[0].operationId, reading, meals, retype }
}

it('confirms a saved Task Type when only its reply is lost', async () => {
  const { repository, server, id, reading } = await typeChange()
  server.reply = false
  await repository.changeQuickType(id, reading)
  expect(repository.state.snapshot?.current?.task_type.name).toBe('Reading')
  await expect(repository.undoSwitch(id)).rejects.toThrow('Undo is no longer available. Reading is running.')
  expect(server.commands).toEqual(['start'])
})

it('checks an unconfirmed Task Type before Undo or a different choice', async () => {
  const { repository, server, id, reading, meals } = await typeChange()
  vi.mocked(fetch).mockImplementationOnce(async (_path, init) => {
    // The change commits, then the connection drops before its reply.
    const body = JSON.parse(String(init?.body))
    expect(body.task_type_id).toBe(3)
    const current = { ...server.snapshot.current!, task_type_id: 3, task_type: reading }
    server.snapshot = { ...server.snapshot, cursor: 9, current, records: [current] }
    server.online = false
    throw new TypeError('Failed to fetch')
  })
  await expect(repository.changeQuickType(id, reading)).rejects.toThrow('Could not confirm the type change')
  await expect(repository.undoSwitch(id)).rejects.toThrow('Reconnect to check whether the type change saved')
  await expect(repository.changeQuickType(id, meals)).rejects.toThrow('Reconnect to check the earlier type change')
  expect(repository.state.pending).toBe(false)
  server.online = true
  await expect(repository.undoSwitch(id)).rejects.toThrow('Undo is no longer available. Reading is running.')
  expect(server.commands).toEqual(['start'])
  expect(server.types).toEqual([])
})

it('keeps Undo and the exact retry when a Task Type change never arrived', async () => {
  const { repository, server, id, reading, meals } = await typeChange()
  server.deliver = false
  server.reply = false
  await expect(repository.changeQuickType(id, reading)).rejects.toThrow('Cannot reach Timebox')
  await expect(repository.changeQuickType(id, reading)).rejects.toThrow('Cannot reach Timebox')
  await expect(repository.changeQuickType(id, meals)).rejects.toThrow('Cannot reach Timebox')
  const operations = server.types.map(body => body.operation_id)
  expect(operations[1]).toBe(operations[0])
  expect(operations[2]).not.toBe(operations[0])
  await repository.undoSwitch(id)
  await vi.waitFor(() => expect(repository.state.pending).toBe(false))
  expect(repository.state.snapshot?.current).toBeNull()
})

it('reports a refused Undo with the activity that is still running', async () => {
  const { repository, server, id, reading, retype } = await typeChange()
  const failures: string[] = []
  repository.subscribeUndoRejected(message => failures.push(message))
  retype(reading)
  await repository.undoSwitch(id)
  await vi.waitFor(() => expect(failures).toEqual(['Undo was not saved because the activity changed. Reading is running.']))
  expect(server.commands).toEqual(['start', 'undo_switch'])
  expect(repository.state.snapshot?.current?.task_type.name).toBe('Reading')
  await repository.refresh()
  expect(failures).toHaveLength(1)
})

it('syncs an Undo queued in another tab before a review write', async () => {
  const { repository, server, id } = await typeChange()
  const other = new ActivityRepository(localStorage, work => work())
  server.online = false
  await repository.undoSwitch(id)
  await repository.refresh()
  expect(repository.hasPendingRecording()).toBe(true)
  expect(other.hasPendingRecording()).toBe(false)
  const write = vi.fn(async () => server.commands.at(-1))
  await expect(other.reviewWrite(write)).rejects.toThrow('Reconnect and finish syncing')
  expect(write).not.toHaveBeenCalled()
  server.online = true
  expect(await other.reviewWrite(write)).toBe('undo_switch')
  expect(other.hasPendingRecording()).toBe(false)
  expect(other.state.snapshot?.current).toBeNull()
})

// The server names the operation that owns each piece of time, so a type it
// resolved while saving can be told apart from a later correction.
// Delivery is serialized across tabs, as the browser's storage lock does.
let queue = Promise.resolve<unknown>(undefined)
const locked = <T,>(work: () => Promise<T>) => {
  const run = queue.then(work, work)
  queue = run.catch(() => {})
  return run
}
async function resolvedSwitch(selection: { path?: string; name?: string }, later?: 'type' | 'name') {
  const resolved = selection.path ? { ...type, id: 9, name: selection.path } : { ...type, name: 'unspecified' }
  const other = { ...type, id: 5, name: 'Meals' }
  const writes: Record<string, unknown>[] = []
  let server: ActivitySnapshot = { ...initial, records: [a, b], provenance: { 1: 'baseline:1', 2: 'baseline:2' } }
  let online = false
  vi.stubGlobal('fetch', vi.fn(async (_path: string, init?: RequestInit) => {
    if (!init?.method) return Response.json(server)
    if (!online) throw new Error('Offline')
    const body = JSON.parse(String(init.body))
    writes.push(body)
    if (body.kind === 'undo_switch') server = { ...initial, cursor: 9 }
    else {
      const at = body.effective.at
      const current = { ...b, id: 30, note: null, start_at: at, name: later === 'name' ? 'Renamed elsewhere' : body.name ?? null,
        task_type_id: later === 'type' ? 5 : resolved.id, task_type: later === 'type' ? other : resolved }
      server = { ...initial, cursor: 4, current, records: [a, { ...b, end_at: at }, current], task_types: [type, resolved, other],
        provenance: { 1: 'baseline:1', 2: 'baseline:2', 30: body.operation_id }, coverage: [
          { start: a.start_at, end: a.end_at, record_id: 1, order: ['', '', 0, 'baseline:1'] },
          { start: b.start_at, end: at, record_id: 2, order: ['', '', 0, 'baseline:2'] },
          { start: at, end: null, record_id: 30, order: [body.action_at, body.device_id, body.sequence, later ? 'later-edit' : body.operation_id] },
        ] }
    }
    return Response.json({ ...server, acknowledgement: { operation_id: body.operation_id, outcome: 'applied' } })
  }))
  const repository = new ActivityRepository(localStorage, locked)
  const offers: ActivitySwitchUndo[] = []
  repository.subscribeSwitch(offer => offers.push(offer))
  await repository.refresh()
  expect(await repository.command('switch', undefined, selection.name, false, selection.path ? { task_type_path: selection.path } : undefined)).toBe(true)
  await repository.refresh()
  return { repository, writes, offers, connect: () => { online = true }, edit: (change: Partial<ActivitySnapshot>) => { server = { ...server, ...change } }, saved: () => server }
}

it.each([[{ name: 'Write checklist' }, 1], [{ path: 'Admin/Checklists' }, 9]] as const)(
  'undoes a switch after the server resolves its Task Type (%j)', async (selection, id) => {
    const { repository, writes, offers, connect } = await resolvedSwitch(selection)
    connect()
    await repository.refresh()
    expect(repository.state.snapshot?.current?.task_type_id).toBe(id)
    await repository.undoSwitch(offers[0].operationId)
    await repository.refresh()
    expect(writes.map(write => write.kind)).toEqual(['switch', 'undo_switch'])
    expect(writes[1].undo_operation_id).toBe(offers[0].operationId)
    expect(repository.state.snapshot?.current).toEqual(b)
  })

it('undoes a resolved switch delivered by another tab', async () => {
  const { repository, writes, offers, connect } = await resolvedSwitch({ name: 'Write checklist' })
  connect()
  await new ActivityRepository(localStorage, locked).refresh()
  await repository.undoSwitch(offers[0].operationId)
  await repository.refresh()
  expect(writes.map(write => write.kind)).toEqual(['switch', 'undo_switch'])
})

it('undoes the latest of two unsynced switches after both types resolve', async () => {
  const { repository, writes, offers } = await resolvedSwitch({ name: 'First' })
  expect(await repository.command('switch', undefined, 'Second')).toBe(true)
  await repository.refresh()
  const pending = JSON.parse(localStorage.getItem(localStorage.key(0)!)!).outbox
  const at = pending.map((c: { effective: { at: string } }) => c.effective.at)
  const unspecified = { ...type, name: 'unspecified' }
  const first = { ...b, id: 30, note: null, name: 'First', task_type: unspecified, start_at: at[0], end_at: at[1] }
  const second = { ...first, id: 31, name: 'Second', start_at: at[1], end_at: null }
  vi.stubGlobal('fetch', vi.fn(async (_path: string, init?: RequestInit) => {
    const snapshot = { ...initial, cursor: 5, current: second, records: [a, { ...b, end_at: at[0] }, first, second],
      provenance: { 2: 'baseline:2', 30: pending[0].operation_id, 31: pending[1].operation_id },
      coverage: [
        { start: b.start_at, end: at[0], record_id: 2, order: ['', '', 0, 'baseline:2'] },
        ...[first, second].map((row, i) => ({ start: row.start_at, end: row.end_at, record_id: row.id,
          order: [pending[i].action_at, pending[i].device_id, pending[i].sequence, pending[i].operation_id] })),
      ] }
    if (!init?.method) return Response.json(snapshot)
    const body = JSON.parse(String(init.body))
    writes.push(body)
    return Response.json({ ...snapshot, acknowledgement: { operation_id: body.operation_id, outcome: 'applied' } })
  }))
  await repository.refresh()
  await expect(repository.undoSwitch(offers[0].operationId)).rejects.toThrow('no longer available')
  await repository.undoSwitch(offers[1].operationId)
  await repository.refresh()
  expect(writes.at(-1)).toMatchObject({ kind: 'undo_switch', undo_operation_id: offers[1].operationId })
})

it.each(['type', 'name'] as const)('refuses Undo when a later %s correction is already in the acknowledgement', async later => {
  const { repository, writes, offers, connect } = await resolvedSwitch({ name: 'Write checklist' }, later)
  connect()
  await repository.refresh()
  await expect(repository.undoSwitch(offers[0].operationId)).rejects.toThrow('no longer available')
  expect(writes.map(write => write.kind)).toEqual(['switch'])
})

it('refuses Undo when the resolved Task Type changes afterwards', async () => {
  const { repository, offers, connect, edit, saved } = await resolvedSwitch({ path: 'Admin/Checklists' })
  connect()
  await repository.refresh()
  const current = { ...saved().current!, task_type_id: 5 }
  edit({ cursor: 6, current, records: [...saved().records.slice(0, -1), current] })
  await repository.refresh()
  await expect(repository.undoSwitch(offers[0].operationId)).rejects.toThrow('no longer available')
  expect(repository.state.snapshot?.current?.task_type_id).toBe(5)
})
