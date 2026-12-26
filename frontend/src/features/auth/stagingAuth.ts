import { confirmDiscard } from '../assistant/localCommands'
import { clearDevice } from '../../lib/notificationDevice'
import { rememberPlanner, forgetPlanner } from './plannerPartition'
import { createClient, type Session } from '@supabase/supabase-js'

export type AccountSession = {
  analytics?: boolean
  generation: number
  accountId: string
  timezone: string
  signal: AbortSignal
  accessToken: () => string
  recheck: () => void
  reauthenticate: () => Promise<void>
  signOut: () => Promise<void>
}

type State = 'checking' | 'signed-out' | 'failed' | 'invalid' | 'refused' | 'unavailable' | 'recoverable' | 'recovery-failed' | AccountSession

export function createStagingAuth(supabaseUrl: string, publishableKey: string) {
  const callback = new URL(location.href)
  const redirectTo = new URL('/', location.origin).href
  const failed = callback.searchParams.has('error') || callback.searchParams.has('error_code') ||
    /[&#](error|access_token|refresh_token)=/.test(callback.hash)
  const code = callback.searchParams.get('code')
  const storageKey = `timebox-staging:${supabaseUrl}`
  const returnKey = `${storageKey}:return`
  if (failed || code !== null) {
    const destination = sessionStorage.getItem(returnKey)
    sessionStorage.removeItem(returnKey)
    const clean = new URL(destination === '/settings' ? '/settings' : '/', location.origin)
    const requestId = destination?.startsWith('mcp:') ? destination.slice(4) : callback.searchParams.get('mcp')
    if (requestId) clean.searchParams.set('mcp', requestId)
    history.replaceState(null, '', clean)
  }

  const { auth } = createClient(supabaseUrl, publishableKey, {
    auth: {
      flowType: 'pkce', detectSessionInUrl: false, persistSession: true, autoRefreshToken: true,
      storageKey,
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
    const admitted = Boolean(lifetime)
    if (typeof state === 'object' && !disposed) {
      clearDevice(state.accountId, verifiedToken)
    }
    lifetime?.abort(next)
    if (!admitted && (next === 'invalid' || next === 'refused' || next === 'recoverable' || next === 'signed-out')) {
      forgetPlanner()
    }
    lifetime = undefined
    verifiedToken = ''
    refreshing = false
    publish(next)
  }

  async function signOut() {
    if (typeof state === 'object' && import.meta.env.MODE === 'multi-user' && (import.meta.env.VITE_BATTLE_PLAN_SYNC ?? '1') === '1') {
      const { plannerSync } = await import('../battle-plan/plannerSync')
      if (plannerSync) return plannerSync.leave(finishSignOut)
    }
    return finishSignOut()
  }

  async function finishSignOut() {
    if (typeof state === 'object' && !confirmDiscard(state.accountId)) return
    leaving = true
    callbackFailed = false
    session = null
    reset('checking')
    try {
      const { error } = await auth.signOut({ scope: 'local' })
      if (error) throw error
      publish('signed-out')
    } catch {
      localStorage.removeItem(storageKey)
      publish('failed')
    } finally {
      leaving = false
    }
  }

  async function signIn(reauthenticate = false) {
    if (session) await signOut()
    if (disposed || session) return
    if (!crypto.subtle) return publish('failed')
    publish('checking')
    try {
      const requestId = new URL(location.href).searchParams.get('mcp')
      if (requestId) sessionStorage.setItem(returnKey, `mcp:${requestId}`)
      else if (reauthenticate && location.pathname === '/settings') sessionStorage.setItem(returnKey, '/settings')
      else sessionStorage.removeItem(returnKey)
      const { error } = await auth.signInWithOAuth({
        provider: 'google', options: { redirectTo, queryParams: { prompt: 'select_account' } },
      })
      if (error && !session) publish('failed')
    } catch {
      if (!session) publish('failed')
    }
  }

  async function verify(current: Session, recover = false) {
    request?.abort()
    request = new AbortController()
    const { signal } = request
    if (!lifetime) publish('checking')
    try {
      const prefix = import.meta.env.VITE_API_BASE_URL || '/api'
      const authorization = `Bearer ${current.access_token}`
      if (recover) {
        const result = await fetch(`${prefix}/account/recover`, {
          method: 'POST', headers: { Authorization: authorization }, redirect: 'error',
          signal: AbortSignal.any([signal, AbortSignal.timeout(12_000)]),
        })
        if (signal.aborted) return
        if (!result.ok) return reset([401, 428].includes(result.status) ? 'invalid' : 'recovery-failed')
      }
      const response = await fetch(`${prefix}/auth/session`, {
        method: 'POST',
        headers: { 'X-Timebox-Platform': 'web', Authorization: authorization, 'Content-Type': 'application/json' },
        body: JSON.stringify({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }),
        signal: AbortSignal.any([signal, AbortSignal.timeout(12_000)]),
        redirect: 'error',
      })
      if (signal.aborted) return
      if (response.status === 403) {
        const body = await response.json().catch(() => null)
        if (!signal.aborted) reset(body?.detail === 'Account pending deletion' ? 'recoverable' : lifetime ? 'invalid' : 'refused')
        return
      }
      if (response.status === 428) return reset('invalid')
      if (response.status === 401) {
        if (refreshing) return reset('invalid')
        refreshing = true
        const { error, data } = await auth.refreshSession()
        if (session === current && refreshing) {
          if (error || !data.session || data.session.access_token === current.access_token) return reset('invalid')
          accept(data.session)
        }
        return
      }
      if (!response.ok) throw new Error()
      const { account_id: accountId, timezone, analytics } = await response.json()
      if (signal.aborted) return
      if (typeof accountId !== 'string' || !accountId.trim() || typeof timezone !== 'string' || !timezone.trim()) {
        throw new Error()
      }
      refreshing = false
      if (typeof state === 'object' && state.accountId !== accountId) reset('checking')
      if (!lifetime) {
        rememberPlanner(accountId)
        lifetime = new AbortController()
        generation++
      }
      const accountSignal = lifetime.signal
      verifiedToken = current.access_token
      if (typeof state === 'object' && state.timezone === timezone) return
      publish({
        generation, accountId, timezone, analytics: analytics === true, signal: accountSignal,
        accessToken() {
          accountSignal.throwIfAborted()
          return verifiedToken
        },
        recheck() {
          if (!accountSignal.aborted && !request && session?.access_token === verifiedToken && !refreshing) void verify(session)
        },
        async reauthenticate() {
          if (!accountSignal.aborted) await signIn(true)
        },
        async signOut() {
          if (!accountSignal.aborted) await signOut()
        },
      })
    } catch {
      if (!signal.aborted) reset('unavailable')
    } finally {
      if (request?.signal === signal) request = undefined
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
    signIn: () => signIn(), signOut,
    recover: () => session && (state === 'recoverable' || state === 'recovery-failed') && verify(session, true),
    retry: () => session && verify(session),
  }
}
