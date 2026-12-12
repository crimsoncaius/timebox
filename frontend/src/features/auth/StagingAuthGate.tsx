import { Fragment, useSyncExternalStore, type ReactNode } from 'react'
import type { AccountSession, createStagingAuth } from './stagingAuth'

const messages = {
  checking: 'Checking your session…',
  'signed-out': 'Sign in to open your day.',
  failed: 'Google sign-in didn’t finish. Please try again.',
  invalid: 'Your session expired. Sign in again.',
  refused: 'Timebox is invite-only. This Google account hasn’t been invited.',
  unavailable: 'Couldn’t reach Timebox. Check your connection and try again.',
}

export function StagingAuthGate({ auth, children }: {
  auth: ReturnType<typeof createStagingAuth>
  children: (session: AccountSession) => ReactNode
}) {
  const state = useSyncExternalStore(auth.subscribe, auth.snapshot)
  if (typeof state === 'object') return <Fragment key={state.generation}>{children(state)}</Fragment>

  return (
    <main className="grid min-h-dvh place-items-center bg-surface px-6 text-on-surface">
      <div className="max-w-sm space-y-4 text-center">
        <h1 className="font-headline text-3xl font-semibold">Timebox</h1>
        <p role="status" className="text-on-surface-variant">{messages[state]}</p>
        {state !== 'checking' && (
          <button className="rounded-lg bg-primary px-5 py-3 font-medium text-on-primary hover:bg-primary-dim"
            onClick={state === 'unavailable' ? auth.retry : auth.signIn}>
            {state === 'unavailable' ? 'Retry' : state === 'refused' ? 'Try another Google account' : 'Sign in with Google'}
          </button>
        )}
        {(state === 'unavailable' || state === 'refused' || state === 'invalid') && (
          <button className="mx-auto block p-2 underline underline-offset-4" onClick={auth.signOut}>Sign out</button>
        )}
      </div>
    </main>
  )
}
