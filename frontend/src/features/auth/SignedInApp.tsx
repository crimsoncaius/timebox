import { lazy, Suspense } from 'react'
import { bindSession } from '../../lib/plannerSession'
import { StagingAuthGate } from './StagingAuthGate'
import { createStagingAuth } from './stagingAuth'

const auth = createStagingAuth(import.meta.env.VITE_SUPABASE_URL, import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY)
const App = lazy(() => import('../../App'))
let generation: number | undefined
auth.subscribe(() => {
  const state = auth.snapshot()
  if (typeof state !== 'object') return
  generation ??= state.generation
  if (generation !== state.generation) location.replace('/')
  else bindSession(state)
})

export default function SignedInApp() {
  return <StagingAuthGate auth={auth}>{session => session.generation === generation
    ? <Suspense fallback={null}><App /></Suspense> : null}</StagingAuthGate>
}
