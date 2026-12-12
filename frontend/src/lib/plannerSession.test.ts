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
    accessToken: () => 'verified', signOut: vi.fn(),
  }
  bindSession(account)
  expect(protocolHeaders()).toEqual({ Authorization: 'Bearer verified', 'X-Timebox-Protocol': 'activity-online-v1' })
  expect(plannerKey('journal')).toBe('planner:first:journal')
  const request = vi.fn().mockResolvedValue(Response.json([]))
  vi.stubGlobal('fetch', request)
  await fetchJson('/projects')
  lifetime.abort()
  expect(request.mock.calls[0][1].signal.aborted).toBe(true)
  expect(() => protocolHeaders()).toThrow()
  expect(() => bindSession({ ...account, accountId: 'second', signal: new AbortController().signal })).toThrow()
})

it('removes the signed-out snapshot without dropping pending work or touching another planner', async () => {
  vi.stubEnv('MODE', 'multi-user')
  const { bindSession, plannerKey } = await import('./plannerSession')
  const lifetime = new AbortController()
  bindSession({ signal: lifetime.signal, generation: 1, accountId: 'first', timezone: 'UTC',
    accessToken: () => 'verified', signOut: vi.fn() })
  const key = plannerKey(`timebox.activity.online.v1:${import.meta.env.VITE_API_BASE_URL ?? '/api'}`)
  const other = key.replace('first:', 'second:')
  const cached = JSON.stringify({ snapshot: { cursor: 42 }, outbox: [{ id: 'pending' }] })
  localStorage.setItem(key, cached)
  localStorage.setItem(other, cached)
  try {
    await import('../features/activity/activityRepository')
    lifetime.abort()
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ snapshot: null, outbox: [{ id: 'pending' }] })
    expect(localStorage.getItem(other)).toBe(cached)
  } finally {
    localStorage.removeItem(key)
    localStorage.removeItem(other)
  }
})
