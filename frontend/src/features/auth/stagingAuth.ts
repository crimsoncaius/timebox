import { createClient, type Session } from '@supabase/supabase-js'

export type AccountSession = {
  generation: number
  accountId: string
  timezone: string
  signal: AbortSignal
  accessToken: () => string
  signOut: () => Promise<void>
}

type State = 'checking' | 'signed-out' | 'failed' | 'invalid' | 'refused' | 'unavailable' | AccountSession

export function createStagingAuth(supabaseUrl: string, publishableKey: string) {
  const callback = new URL(location.href)
  const redirectTo = new URL('/', location.origin).href
  const failed = callback.searchParams.has('error') || callback.searchParams.has('error_code') ||
    /[&#](error|access_token|refresh_token)=/.test(callback.hash)
  const code = callback.searchParams.get('code')
  if (failed || code !== null) history.replaceState(null, '', redirectTo)

  const { auth } = createClient(supabaseUrl, publishableKey, {
    auth: {
      flowType: 'pkce', detectSessionInUrl: false, persistSession: true, autoRefreshToken: true,
      storageKey: `timebox-staging:${supabaseUrl}`,
    },
  })
  let state: State = 'checking'
  const listeners = new Set<() => void>()
  let session: Session | null = null
  let verifiedToken = ''
  let request: AbortController | undefined
  let lifetime: AbortController | undefined
  let generation = 0
  let refreshing = false
  let leaving = false
  let disposed = false
  let callbackFailed = failed

  function publish(next: State) {
    if (disposed) return
    state = next
    for (const listener of listeners) listener()
  }

  function reset(next: State) {
    request?.abort()
    lifetime?.abort()
    lifetime = undefined
    verifiedToken = ''
    refreshing = false
    publish(next)
  }

  async function signOut() {
    leaving = true
    callbackFailed = false
    session = null
    reset('checking')
    try {
      const { error } = await auth.signOut({ scope: 'local' })
      publish(error ? 'failed' : 'signed-out')
    } catch {
      publish('failed')
    } finally {
      leaving = false
    }
  }

  async function signIn() {
    if (session) await signOut()
    if (disposed || session) return
    if (!crypto.subtle) return publish('failed')
    publish('checking')
    try {
      const { error } = await auth.signInWithOAuth({
        provider: 'google', options: { redirectTo, queryParams: { prompt: 'select_account' } },
      })
      if (error && !session) publish('failed')
    } catch {
      if (!session) publish('failed')
    }
  }

  async function verify(current: Session) {
    request?.abort()
    request = new AbortController()
    const { signal } = request
    if (!lifetime) publish('checking')
    try {
      const response = await fetch(`${import.meta.env.VITE_API_BASE_URL || '/api'}/auth/session`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${current.access_token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }),
        signal: AbortSignal.any([signal, AbortSignal.timeout(12_000)]),
        redirect: 'error',
      })
      if (signal.aborted) return
      if (response.status === 403) return reset('refused')
      if (response.status === 401) {
        if (refreshing) return reset('invalid')
        lifetime?.abort()
        lifetime = undefined
        publish('checking')
        refreshing = true
        const { error, data } = await auth.refreshSession()
        if (session === current && refreshing) {
          if (error || !data.session || data.session.access_token === current.access_token) return reset('invalid')
          accept(data.session)
        }
        return
      }
      if (!response.ok) throw new Error()
      const { account_id: accountId, timezone } = await response.json()
      if (signal.aborted) return
      if (typeof accountId !== 'string' || !accountId.trim() || typeof timezone !== 'string' || !timezone.trim()) {
        throw new Error()
      }
      refreshing = false
      if (typeof state === 'object' && state.accountId !== accountId) reset('checking')
      if (!lifetime) {
        lifetime = new AbortController()
        generation++
      }
      const accountSignal = lifetime.signal
      verifiedToken = current.access_token
      if (typeof state === 'object' && state.timezone === timezone) return
      publish({
        generation, accountId, timezone, signal: accountSignal,
        accessToken() {
          accountSignal.throwIfAborted()
          return verifiedToken
        },
        async signOut() {
          if (!accountSignal.aborted) await signOut()
        },
      })
    } catch {
      if (!signal.aborted) reset('unavailable')
    }
  }

  function accept(next: Session | null) {
    if (disposed || leaving) return
    if (!next || next.user.id !== session?.user.id) reset(next ? 'checking' : 'signed-out')
    else if (next.access_token === session?.access_token) return
    session = next
    if (next) void verify(next)
  }

  async function start() {
    if (!failed && code !== null) {
      try {
        callbackFailed = !code || !!(await auth.exchangeCodeForSession(code)).error
      } catch {
        callbackFailed = true
      }
    }
    if (disposed) return
    auth.onAuthStateChange((_event, next) => {
      if (disposed || leaving) return
      if (callbackFailed) {
        session = next
        if (!next) callbackFailed = false
        publish('failed')
      } else accept(next)
    })
  }
  void start()

  return {
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    snapshot: () => state,
    dispose() {
      disposed = true
      session = null
      reset('signed-out')
      listeners.clear()
      return auth.dispose()
    },
    signIn, signOut,
    retry: () => session && verify(session),
  }
}
