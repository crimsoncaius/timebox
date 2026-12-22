import { afterEach, expect, it, vi } from 'vitest'

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.resetModules()
  sessionStorage.removeItem('timebox.api-key')
})

it('requires a verified session, ignores legacy keys and cancels stale requests', async () => {
  vi.stubEnv('MODE', 'multi-user')
  sessionStorage.setItem('timebox.api-key', 'legacy')
  const { bindSession, plannerKey } = await import('./plannerSession')
  const { protocolHeaders, fetchJson } = await import('./api/client')
  expect(() => protocolHeaders()).toThrow('Sign in required')
  const lifetime = new AbortController()
  const account = {
    signal: lifetime.signal, generation: 1, accountId: 'first', timezone: 'UTC',
    accessToken: () => 'verified', signOut: vi.fn(), recheck: vi.fn(), reauthenticate: vi.fn(),
  }
  bindSession(account)
  expect(protocolHeaders()).toEqual({ Authorization: 'Bearer verified', 'X-Timebox-Platform': 'web', 'X-Timebox-Protocol': 'activity-online-v1' })
  expect(plannerKey('journal')).toBe('planner:first:journal')
  const request = vi.fn().mockResolvedValue(Response.json([]))
  vi.stubGlobal('fetch', request)
  await fetchJson('/projects')
  const { streamAssistant } = await import('../features/assistant/assistantStream')
  request.mockResolvedValueOnce(Response.json({ detail: 'Not allowed' }, { status: 403 }))
  await expect(streamAssistant('/assistant/run', 'run', 'test', new AbortController().signal, vi.fn())).rejects.toThrow('Not allowed')
  expect(request.mock.calls[1][1]).toMatchObject({ redirect: 'error', cache: 'no-store', headers: { Authorization: 'Bearer verified' } })
  expect(request.mock.calls[1][1].headers).not.toHaveProperty('X-API-Key')
  expect(account.recheck).toHaveBeenCalledOnce()
  lifetime.abort()
  expect(request.mock.calls[0][1].signal.aborted).toBe(true)
  expect(request.mock.calls[1][1].signal.aborted).toBe(true)
  expect(() => protocolHeaders()).toThrow()
  expect(() => bindSession({ ...account, accountId: 'second', signal: new AbortController().signal })).toThrow()
})

it('removes the signed-out snapshot without dropping pending work or touching another planner', async () => {
  vi.stubEnv('MODE', 'multi-user')
  const { bindSession, plannerKey } = await import('./plannerSession')
  const lifetime = new AbortController()
  bindSession({ signal: lifetime.signal, generation: 1, accountId: 'first', timezone: 'UTC',
    accessToken: () => 'verified', signOut: vi.fn(), recheck: vi.fn(), reauthenticate: vi.fn() })
  const key = plannerKey(`timebox.activity.online.v1:${import.meta.env.VITE_API_BASE_URL ?? '/api'}`)
  const other = key.replace('first:', 'second:')
  const submissions = plannerKey(`timebox.assistant.task-submissions.v1:${import.meta.env.VITE_API_BASE_URL ?? '/api'}`)
  localStorage.setItem(submissions, JSON.stringify([{ resolved: true, result: 'private' }, { resolved: false, operationId: 'pending', result: 'private' }]))
  const cached = JSON.stringify({ snapshot: { cursor: 42 }, outbox: [{ id: 'pending' }] })
  localStorage.setItem(key, cached)
  localStorage.setItem(other, cached)
  try {
    await import('../features/assistant/taskSubmissions')
    lifetime.abort()
    expect(JSON.parse(localStorage.getItem(submissions)!)).toEqual([{ resolved: false, operationId: 'pending' }])
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ snapshot: null, outbox: [{ id: 'pending' }] })
    expect(localStorage.getItem(other)).toBe(cached)
  } finally {
    localStorage.removeItem(key)
    localStorage.removeItem(other)
    localStorage.removeItem(submissions)
  }
})

it('does not initialize an existing planner from the device zone while traveling', async () => {
  vi.stubEnv('MODE', 'multi-user')
  const { bindSession, plannerKey } = await import('./plannerSession')
  const lifetime = new AbortController()
  bindSession({ signal: lifetime.signal, generation: 1, accountId: 'traveler', timezone: 'America/New_York',
    accessToken: () => 'verified', signOut: vi.fn(), recheck: vi.fn(), reauthenticate: vi.fn() })
  const key = plannerKey(`timebox.activity.online.v1:${import.meta.env.VITE_API_BASE_URL ?? '/api'}`)
  const { ActivityRepository } = await import('../features/activity/activityRepository')
  const request = vi.fn(async () => Response.json({ protocol: 'activity-online-v1', cursor: 1,
    server_at: '2026-11-01T06:00:00Z', reporting_timezone: 'America/New_York', reporting_timezone_initialized: false, current: null, records: [] }))
  vi.stubGlobal('fetch', request)
  try {
    const repository = new ActivityRepository(localStorage, work => work())
    await repository.refresh()
    expect(request).toHaveBeenCalledOnce()
    expect(repository.state.snapshot?.reporting_timezone).toBe('America/New_York')
  } finally {
    lifetime.abort()
    localStorage.removeItem(key)
  }
})
