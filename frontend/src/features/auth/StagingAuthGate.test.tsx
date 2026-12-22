import { StrictMode } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { THEME_STORAGE_KEY } from '../../lib/theme'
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
  localStorage.removeItem(THEME_STORAGE_KEY)
  sessionStorage.clear()
  document.documentElement.classList.remove('dark')
  document.documentElement.style.removeProperty('color-scheme')
})

it('shows the invitation and starts Google sign-in from the keyboard', async () => {
  const user = userEvent.setup()
  mount()
  expect(screen.getByRole('status')).toHaveTextContent('Checking your session…')
  expect(screen.queryByRole('button')).toBeNull()

  emit(null, 'INITIAL_SESSION')
  expect(screen.getByRole('heading', { level: 1, name: 'Open your day' })).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('Use the Google account invited to Timebox.')
  const signIn = screen.getByRole('button', { name: 'Sign in with Google' })
  await user.tab()
  expect(signIn).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(sdk.signInWithOAuth).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ provider: 'google' }))
  expect(screen.getByRole('status')).toHaveTextContent('Checking your session…')
})

it('follows the system theme at sign-in and respects a saved override', () => {
  const colorScheme = Object.assign(new EventTarget(), { matches: true })
  vi.stubGlobal('matchMedia', vi.fn(() => colorScheme))
  mount()
  emit(null, 'INITIAL_SESSION')
  expect(document.documentElement).toHaveClass('dark')
  expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull()

  colorScheme.matches = false
  colorScheme.dispatchEvent(new Event('change'))
  expect(document.documentElement).not.toHaveClass('dark')

  localStorage.setItem(THEME_STORAGE_KEY, 'light')
  colorScheme.matches = true
  colorScheme.dispatchEvent(new Event('change'))
  expect(document.documentElement).not.toHaveClass('dark')

  localStorage.setItem(THEME_STORAGE_KEY, 'dark')
  window.dispatchEvent(new StorageEvent('storage', { key: THEME_STORAGE_KEY }))
  expect(document.documentElement).toHaveClass('dark')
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
    method: 'POST', headers: { 'X-Timebox-Platform': 'web', Authorization: 'Bearer alice', 'Content-Type': 'application/json' },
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

it('keeps a pending deletion outside the planner until recovery and re-verification succeed', async () => {
  post.mockResolvedValueOnce(Response.json({ detail: 'Account pending deletion' }, { status: 403 }))
    .mockResolvedValueOnce(Response.json({ status: 'active' })).mockResolvedValueOnce(approved('one'))
  mount()
  emit(session('alice'))
  const recover = await screen.findByRole('button', { name: 'Recover account' })
  expect(screen.queryByRole('textbox')).toBeNull()
  expect(post).toHaveBeenCalledOnce()
  fireEvent.click(recover)
  await screen.findByText('Logout one')
  expect(post).toHaveBeenNthCalledWith(2, '/api/account/recover', expect.objectContaining({
    method: 'POST', headers: { Authorization: 'Bearer alice' }, redirect: 'error',
  }))
  expect(post.mock.calls[2][0]).toBe('/api/auth/session')
})

it('restores only the consent request through the PKCE callback', async () => {
  history.replaceState(null, '', '/?mcp=request-1&other=ignored')
  mount()
  emit(null, 'INITIAL_SESSION')
  fireEvent.click(screen.getByText('Sign in with Google'))
  expect(sdk.signInWithOAuth).toHaveBeenCalledWith(expect.objectContaining({
    options: expect.objectContaining({ redirectTo: `${location.origin}/` }),
  }))
  history.replaceState(null, '', '/?code=temporary')
  sdk.exchangeCodeForSession.mockResolvedValue({ error: null })
  createStagingAuth('https://example.test', 'public-test-key')
  expect(location.search).toBe('?mcp=request-1')
  expect(sessionStorage.length).toBe(0)
})

it('keeps drafts through an expired API token only after verifying the renewed identity', async () => {
  post.mockResolvedValueOnce(approved('one')).mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(approved('one'))
  sdk.refreshSession.mockResolvedValue({ data: { session: session('alice', 'renewed') }, error: null })
  mount()
  emit(session('alice'))
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'draft' } })
  account.recheck()
  await waitFor(() => expect(account.accessToken()).toBe('renewed'))
  expect(screen.getByRole('textbox')).toHaveValue('draft')
})

it('coalesces remote revocation checks and closes the signed-in planner', async () => {
  post.mockResolvedValueOnce(approved('one')).mockResolvedValueOnce(Response.json({ detail: 'Access denied' }, { status: 403 }))
  mount()
  emit(session('alice'))
  await screen.findByText('Logout one')
  account.recheck()
  account.recheck()
  await screen.findByText(/session expired/)
  expect(post).toHaveBeenCalledTimes(2)
  expect(account.signal.aborted).toBe(true)
  expect(screen.queryByRole('textbox')).toBeNull()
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
