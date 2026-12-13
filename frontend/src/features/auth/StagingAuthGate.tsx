import { Fragment, useEffect, useSyncExternalStore, type ReactNode } from 'react'
import { applyDocumentTheme, preferredTheme, THEME_STORAGE_KEY } from '../../lib/theme'
import type { AccountSession, createStagingAuth } from './stagingAuth'
import './StagingAuthGate.css'

const messages = {
  checking: 'Checking your session…',
  'signed-out': 'Use the Google account invited to Timebox.',
  failed: 'Google sign-in didn’t finish. Please try again.',
  invalid: 'Your session expired. Sign in again.',
  refused: 'Timebox is invite-only. This Google account hasn’t been invited.',
  unavailable: 'Couldn’t reach Timebox. Check your connection and try again.',
  recoverable: 'Your account is scheduled for deletion. Recover it within 30 days of your request to keep your planner.',
  'recovery-failed': 'Couldn’t recover your account. Try again or sign in with another account.',
}

export function StagingAuthGate({ auth, children }: {
  auth: ReturnType<typeof createStagingAuth>
  children: (session: AccountSession) => ReactNode
}) {
  const state = useSyncExternalStore(auth.subscribe, auth.snapshot)
  const signedIn = typeof state === 'object'

  useEffect(() => {
    if (signedIn) return
    const colorScheme = window.matchMedia?.('(prefers-color-scheme: dark)')
    const syncTheme = () => applyDocumentTheme(preferredTheme(), false)
    const onStorage = (event: StorageEvent) => {
      if (event.key === THEME_STORAGE_KEY || event.key === null) syncTheme()
    }
    syncTheme()
    colorScheme?.addEventListener('change', syncTheme)
    window.addEventListener('storage', onStorage)
    return () => {
      colorScheme?.removeEventListener('change', syncTheme)
      window.removeEventListener('storage', onStorage)
    }
  }, [signedIn])

  if (signedIn) return <Fragment key={state.generation}>{children(state)}</Fragment>

  const retry = state === 'unavailable'
  const recover = state === 'recoverable' || state === 'recovery-failed'
  const error = state !== 'checking' && state !== 'signed-out'

  return (
    <main className="staging-auth-gate">
      <div className="staging-auth-art" aria-hidden="true" />
      <section className="staging-auth-login">
        <div className="staging-auth-brand">
          <svg className="staging-auth-mark" viewBox="0 0 40 40" aria-hidden="true">
            <rect width="40" height="40" rx="11" fill="#2d3435" />
            <g fill="#f5f5f4">
              <rect x="8" y="9" width="11" height="10" rx="1.6" />
              <rect x="8" y="21" width="11" height="10" rx="1.6" />
            </g>
            <g fill="#7dd3c8">
              <rect x="21" y="9" width="11" height="14" rx="1.6" />
              <rect x="21" y="25" width="11" height="6" rx="1.6" />
            </g>
          </svg>
          Timebox
        </div>
        <h1>Open your day</h1>
        <p role="status" className="staging-auth-status" data-error={error || undefined}>{messages[state]}</p>
        {state !== 'checking' && (
          <button type="button" className="staging-auth-action" onClick={recover ? auth.recover : retry ? auth.retry : auth.signIn}>
            {!retry && !recover && (
              <svg className="staging-auth-google" viewBox="0 0 18 18" aria-hidden="true">
                <path fill="#4285f4" d="M17.64 9.205c0-.638-.057-1.252-.164-1.841H9v3.482h4.844a4.14 4.14 0 0 1-1.796 2.716v2.258h2.908c1.702-1.567 2.684-3.875 2.684-6.615Z" />
                <path fill="#34a853" d="M9 18c2.43 0 4.468-.806 5.957-2.18l-2.908-2.258c-.806.54-1.837.86-3.049.86-2.344 0-4.328-1.584-5.036-3.711H.957v2.332A9 9 0 0 0 9 18Z" />
                <path fill="#fbbc05" d="M3.964 10.71A5.4 5.4 0 0 1 3.682 9c0-.594.102-1.17.282-1.71V4.957H.957A9 9 0 0 0 0 9c0 1.452.348 2.827.957 4.043Z" />
                <path fill="#ea4335" d="M9 3.58c1.32 0 2.504.453 3.437 1.345l2.579-2.58A8.65 8.65 0 0 0 9 0 9 9 0 0 0 .957 4.957L3.964 7.29C4.672 5.162 6.656 3.58 9 3.58Z" />
              </svg>
            )}
            <span>{recover ? 'Recover account' : retry ? 'Retry' : state === 'refused' ? 'Try another Google account' : 'Sign in with Google'}</span>
          </button>
        )}
        {(recover || retry || state === 'refused' || state === 'invalid') && (
          <button type="button" className="staging-auth-exit" onClick={auth.signOut}>Sign out</button>
        )}
      </section>
    </main>
  )
}
