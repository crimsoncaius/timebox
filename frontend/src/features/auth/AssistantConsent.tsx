import { useState } from 'react'
import { settingsButtonClassName } from '../../components/SettingsControls'
import { fetchJson } from '../../lib/api/client'
import { plannerSession } from '../../lib/plannerSession'
import { AccountError } from './AccountError'
import { useAccountData, type Account } from './useAccountData'

type Request = { client: string; redirect_uri: string; write_requested: boolean }

export function AssistantConsent({ requestId }: { requestId: string }) {
  const path = `/account/mcp/consent/${encodeURIComponent(requestId)}`
  const { data, busy, run, error, reload } = useAccountData<Request>(path)
  const account = useAccountData<Account>('/account')
  const [write, setWrite] = useState(false)

  function decide(approve: boolean) {
    if (!data || !account.data) return
    void run(async () => {
      const { redirect_url } = await fetchJson<{ redirect_url: string }>(path, {
        method: 'POST', body: JSON.stringify({ approve, write: approve && data.write_requested && write }),
      })
      const target = new URL(redirect_url)
      const loopback = target.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(target.hostname)
      if (!redirect_url.startsWith(`${data.redirect_uri}?`) || (target.protocol !== 'https:' && !loopback)) {
        throw new Error('The return address did not match. Restart the connection from your assistant.')
      }
      plannerSession()!.signal.throwIfAborted()
      location.replace(redirect_url)
    }, false)
  }

  return <main className="mx-auto max-w-xl space-y-6 wrap-anywhere px-6 py-12 text-on-surface dark:text-dark-on-surface">
    <h1 className="font-headline text-3xl font-light tracking-tight">Connect an assistant to Timebox?</h1>
    {(busy || account.busy) && <p role="status">Checking request…</p>}
    <AccountError error={error} reload={reload} />
    <AccountError error={account.error} reload={account.reload} />
    {data && account.data && <>
      <p>Signed in as <bdi>{account.data.email}</bdi></p>
      <dl className="space-y-2 rounded-xl bg-surface-container-low p-5 dark:bg-dark-surface-container">
        <dt className="text-sm">Client name (unverified)</dt>
        <dd><bdi>{data.client}</bdi></dd>
        <dt className="pt-2 text-sm">Return address</dt>
        <dd><bdi dir="ltr">{data.redirect_uri}</bdi></dd>
      </dl>
      <p>Allow this assistant to read your planner, including private notes. Only continue if you recognize the return address and trust the client.</p>
      {data.write_requested && <label className="flex min-h-11 items-center gap-3">
        <input type="checkbox" checked={write} disabled={busy} onChange={event => setWrite(event.target.checked)} />
        Also allow changes to my planner
      </label>}
      <p className="text-sm">You can revoke access in Settings. Signing out does not disconnect assistants.</p>
      <div className="flex flex-wrap gap-3">
        <button className={settingsButtonClassName} disabled={busy} onClick={() => decide(false)}>Deny</button>
        <button className="min-h-11 rounded-full bg-planned px-5 text-sm text-on-planned disabled:opacity-50" disabled={busy} onClick={() => decide(true)}>Allow</button>
      </div>
    </>}
    <a className="inline-block py-2 text-sm underline" href="/">Return to Timebox</a>
  </main>
}
