import { StrictMode } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { StagingAuthGate } from './StagingAuthGate'
import { createStagingAuth, type AccountSession } from './stagingAuth'

const sdk = vi.hoisted(() => ({
  onAuthStateChange: vi.fn(), exchangeCodeForSession: vi.fn(), signInWithOAuth: vi.fn(),
  signOut: vi.fn(), refreshSession: vi.fn(),
}))
const createClient = vi.hoisted(() => vi.fn(() => ({ auth: sdk })))
vi.mock('@supabase/supabase-js', () => ({ createClient }))

const post = vi.fn()
const session = (id: string, token = id) => ({ user: { id }, access_token: token })
const approved = (id: string) => Response.json({ account_id: id, timezone: 'Asia/Singapore' })
let account: AccountSession

function mount() {
  const auth = createStagingAuth('https://example.test', 'public-test-key')
  render(<StrictMode><StagingAuthGate auth={auth}>{current => {
    account = current
    return <><input aria-label="Draft" /><button onClick={current.signOut}>Logout {current.accountId}</button></>
  }}</StagingAuthGate></StrictMode>)
}

function emit(next: ReturnType<typeof session> | null, event = 'SIGNED_IN') {
  act(() => sdk.onAuthStateChange.mock.calls[0][0](event, next))
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.stubGlobal('fetch', post)
  vi.stubEnv('VITE_API_BASE_URL', '')
  sdk.signOut.mockResolvedValue({ error: null })
  sdk.signInWithOAuth.mockResolvedValue({ error: null })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  history.replaceState(null, '', '/')
})

it('cleans the PKCE callback and exchanges once under StrictMode before restoring Day', async () => {
  history.replaceState(null, '', '/?code=temporary')
  sdk.exchangeCodeForSession.mockResolvedValue({ error: null })
  mount()
  expect(location.search).toBe('')
  expect(createClient).toHaveBeenCalledWith('https://example.test', 'public-test-key', {
    auth: expect.objectContaining({ flowType: 'pkce', persistSession: true, autoRefreshToken: true, detectSessionInUrl: false }),
  })
  await waitFor(() => expect(sdk.onAuthStateChange).toHaveBeenCalledOnce())
  expect(sdk.exchangeCodeForSession).toHaveBeenCalledExactlyOnceWith('temporary')
  post.mockResolvedValueOnce(approved('one'))
  emit(session('alice'), 'INITIAL_SESSION')
  await screen.findByText('Logout one')
  expect(account.timezone).toBe('Asia/Singapore')
  expect(post).toHaveBeenCalledWith('/api/auth/session', expect.objectContaining({
    method: 'POST', headers: { Authorization: 'Bearer alice', 'Content-Type': 'application/json' },
    body: JSON.stringify({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }),
  }))
})

it('does not open a prior account after a canceled callback', () => {
  history.replaceState(null, '', '/?error=access_denied#error_description=private')
  mount()
  emit(session('alice'), 'INITIAL_SESSION')
  expect(location.href).toBe(`${location.origin}/`)
  expect(screen.getByRole('status')).toHaveTextContent('didn’t finish')
  emit(session('alice', 'renewed'), 'TOKEN_REFRESHED')
  expect(post).not.toHaveBeenCalled()
})

it('refuses uninvited users and signs out locally before requesting another account', async () => {
  post.mockResolvedValueOnce(new Response(null, { status: 403 }))
  mount()
  emit(session('alice'))
  fireEvent.click(await screen.findByText('Try another Google account'))
  await waitFor(() => expect(sdk.signInWithOAuth).toHaveBeenCalledWith({
    provider: 'google', options: { redirectTo: `${location.origin}/`, queryParams: { prompt: 'select_account' } },
  }))
  expect(sdk.signOut).toHaveBeenCalledWith({ scope: 'local' })
  expect(screen.queryByRole('textbox')).toBeNull()
})

it('retries transient errors without another redirect', async () => {
  post.mockRejectedValueOnce(new Error()).mockResolvedValueOnce(approved('one'))
  mount()
  emit(session('alice'))
  fireEvent.click(await screen.findByText('Retry'))
  await screen.findByText('Logout one')
  expect(sdk.signInWithOAuth).not.toHaveBeenCalled()
})

it('bounds 401 recovery even when refresh emits before its promise resolves', async () => {
  post.mockResolvedValue(new Response(null, { status: 401 }))
  sdk.refreshSession.mockImplementation(async () => {
    const next = session('alice', 'renewed')
    emit(next, 'TOKEN_REFRESHED')
    return { data: { session: next }, error: null }
  })
  mount()
  emit(session('alice'))
  await screen.findByText(/session expired/)
  expect(sdk.refreshSession).toHaveBeenCalledOnce()
  expect(post).toHaveBeenCalledTimes(2)
})

it('preserves drafts on renewal, invalidates old handles on switch and logout', async () => {
  post.mockResolvedValueOnce(approved('one')).mockResolvedValueOnce(approved('one')).mockResolvedValueOnce(approved('two'))
  mount()
  emit(session('alice'))
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'private' } })
  const first = account
  emit(session('alice', 'renewed'), 'TOKEN_REFRESHED')
  await waitFor(() => expect(first.accessToken()).toBe('renewed'))
  expect(screen.getByRole('textbox')).toHaveValue('private')
  emit(session('bob'))
  expect(first.signal.aborted).toBe(true)
  expect(first.accessToken).toThrow()
  await screen.findByText('Logout two')
  expect(screen.getByRole('textbox')).toHaveValue('')
  await first.signOut()
  expect(sdk.signOut).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Logout two'))
  expect(account.signal.aborted).toBe(true)
  await screen.findByText('Sign in with Google')
})

it('ignores late responses even when transport ignores cancellation', async () => {
  let resolve!: (response: Response) => void
  post.mockReturnValueOnce(new Promise<Response>(done => { resolve = done })).mockResolvedValueOnce(approved('two'))
  mount()
  emit(session('alice'))
  emit(session('bob'))
  expect(post.mock.calls[0][1].signal.aborted).toBe(true)
  await screen.findByText('Logout two')
  await act(async () => resolve(approved('one')))
  expect(screen.getByText('Logout two')).toBeVisible()
  emit(null, 'SIGNED_OUT')
  expect(account.signal.aborted).toBe(true)
  expect(screen.queryByRole('textbox')).toBeNull()
})

it('does not give an old account a renewed token if the server mapping changes', async () => {
  post.mockResolvedValueOnce(approved('one')).mockResolvedValueOnce(approved('two'))
  mount()
  emit(session('alice'))
  await screen.findByText('Logout one')
  const first = account
  emit(session('alice', 'new-token'), 'TOKEN_REFRESHED')
  expect(first.accessToken()).toBe('alice')
  await screen.findByText('Logout two')
  expect(first.accessToken).toThrow()
  expect(account.accessToken()).toBe('new-token')
})
