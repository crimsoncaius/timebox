import { settingsButtonClassName } from '../../components/SettingsControls'
import { ApiHttpError } from '../../lib/api/client'
import { errorMessage } from '../../lib/errors'
import { plannerSession } from '../../lib/plannerSession'

export function AccountError({ error, reload }: { error: unknown; reload: () => void }) {
  if (!error) return null
  const recent = error instanceof ApiHttpError && error.status === 428
  return <div role="alert" className="flex flex-wrap items-center gap-3 px-4 py-2 text-sm">
    <span>{recent ? 'For security, sign in with Google again and retry this action within 15 minutes.' : errorMessage(error, 'Could not reach Timebox.')}</span>
    <button className={settingsButtonClassName} onClick={recent ? plannerSession()!.reauthenticate : reload}>
      {recent ? 'Sign in again' : 'Reload'}
    </button>
  </div>
}
