import { expect, it, vi } from 'vitest'
import { createStagingAuth } from './stagingAuth'

it('restores a persisted Supabase session and removes it on local logout', async () => {
  const origin = 'https://example.test'
  const key = `timebox-staging:${origin}`
  localStorage.setItem(key, JSON.stringify({
    user: { id: 'alice' }, access_token: 'synthetic', refresh_token: 'fake',
    expires_at: Math.floor(Date.now() / 1000) + 3600, token_type: 'bearer',
  }))
  vi.stubEnv('VITE_API_BASE_URL', '/test')
  const fetch = vi.fn(async (url: string) => {
    if (url === '/test/auth/session') return Response.json({ account_id: 'one', analytics: true, timezone: 'UTC' })
    if (url.startsWith(`${origin}/auth/v1/logout`)) return new Response(null, { status: 204 })
    throw new Error('Unexpected request')
  })
  vi.stubGlobal('fetch', fetch)
  const auth = createStagingAuth(origin, 'public-test-key')
  try {
    await vi.waitFor(() => expect(auth.snapshot()).toMatchObject({ accountId: 'one', analytics: true }))
    await auth.signOut()
    expect(localStorage.getItem(key)).toBeNull()
    expect(auth.snapshot()).toBe('signed-out')
  } finally {
    await auth.dispose()
    localStorage.removeItem(key)
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  }
})
