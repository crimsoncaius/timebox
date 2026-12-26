import { plannerSync } from '../battle-plan/plannerSync'
import { useState } from 'react'
import { SettingsRow, SettingsSection, SettingsToggle, settingsButtonClassName as button, settingsInputClassName } from '../../components/SettingsControls'
import { ApiHttpError, fetchExport, fetchVoid } from '../../lib/api/client'
import { plannerSession } from '../../lib/plannerSession'
import { AccountError } from '../auth/AccountError'
import { useAccountData, type Account } from '../auth/useAccountData'

type Grant = { id: string; assistant_id: string; write_paused: boolean; client: string; created_at: string; permissions: string[] }
type Directory = {
  accounts: { id: string; email: string; status: string; created_at: string; last_sign_in_at: string | null; provider: string }[]
  invitations: { email: string; issued_at: string }[]
}

const destructive = `${button} text-error! dark:text-error-container!`
const date = (value: string) => new Date(value).toLocaleString()

async function downloadPlanner() {
  const file = await fetchExport()
  plannerSession()!.signal.throwIfAborted()
  const link = document.createElement('a')
  link.href = URL.createObjectURL(file)
  link.download = 'timebox.json'
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

export function AccountSettings() {
  const session = plannerSession()!
  const { data, busy, run, error, reload } = useAccountData<Account>('/account')
  const [manage, setManage] = useState(false)

  function endSessions(action: 'delete' | 'sign-out-all') {
    const message = action === 'delete'
      ? `Delete ${data?.email} and disconnect its integrations? You can sign in to recover your planner for 30 days. After that it will be permanently deleted.`
      : 'Sign out of Timebox on all devices? Connected assistants will keep their access.'
    if (window.confirm(message)) void run(async () => {
      const revoke = () => fetchVoid(`/account/${action}`, { method: 'POST' })
      if (plannerSync) await plannerSync.withDrainedQueue(revoke)
      else await revoke()
      await session.signOut()
    }, false)
  }

  return <>
    <SettingsSection id="settings-account" title="Account" scope="shared">
      <SettingsRow label="Google account" description={data ? <bdi className="wrap-anywhere">{data.email}</bdi> : busy ? 'Loading account…' : undefined}>
        <button className={button} onClick={session.signOut}>Sign out on this device</button>
      </SettingsRow>
      {data && <fieldset disabled={busy} className="min-w-0 space-y-2">
        <SettingsRow label="Sign out everywhere" description="Ends all Timebox sessions. Connected assistants keep their access.">
          <button className={button} onClick={() => endSessions('sign-out-all')}>Sign out on all devices</button>
        </SettingsRow>
        <SettingsRow label="Planner data" description="Download your saved data as a JSON file.">
          <button className={button} onClick={() => void run(downloadPlanner, false)}>Export data</button>
        </SettingsRow>
        {!data.admin && <SettingsRow label="Delete account" description="Sign in within 30 days to recover your planner. After that, deletion is permanent.">
          <button className={destructive} onClick={() => endSessions('delete')}>Delete account</button>
        </SettingsRow>}
        {data.admin && <SettingsRow label="Administrator" description="Manage invitations and account access, not other people’s planners.">
          <button className={button} aria-expanded={manage} onClick={() => setManage(!manage)}>{manage ? 'Close access list' : 'Manage access'}</button>
        </SettingsRow>}
      </fieldset>}
      <AccountError error={error} reload={reload} />
    </SettingsSection>
    {data?.admin && manage && <AccessSettings />}
    <AssistantSettings />
  </>
}

function AssistantSettings() {
  const { data, busy, run, error, reload } = useAccountData<Grant[]>('/account/grants')
  const [outcome, setOutcome] = useState<{ gone: true } | { gone: false; disconnected: string }>()
  function change(path: string, options: RequestInit, disconnected?: string) {
    setOutcome(undefined)
    void run(async () => {
      try {
        await fetchVoid(path, options)
        if (disconnected) setOutcome({ gone: false, disconnected })
      } catch (reason) {
        // Another client already removed it. Reload the list instead of offering a retry.
        if (!(reason instanceof ApiHttpError && reason.status === 404)) throw reason
        setOutcome({ gone: true })
      }
    })
  }
  const groups = new Map<string, Grant[]>()
  for (const grant of data ?? []) {
    const id = grant.assistant_id ?? grant.id
    const connections = groups.get(id)
    if (connections) connections.push(grant)
    else groups.set(id, [grant])
  }
  const reconnected = outcome?.gone === false && groups.get(outcome.disconnected)?.[0].client
  const notice = outcome?.gone ? 'That access was already removed. The list is now up to date.'
    : reconnected ? `Removed the listed connections. ${reconnected} has a newer connection that still has access.`
    : undefined
  return <SettingsSection id="settings-grants" title="Connected assistants" scope="shared">
    {!data && busy && <p role="status" className="px-4 text-sm">Loading assistants…</p>}
    {data?.length === 0 && <p className="px-4 text-sm">No assistants connected.</p>}
    {[...groups].map(([id, connections]) => {
      const first = connections[0]
      const allowed = connections.some(g => g.permissions.includes('write'))
      const adjustable = first.assistant_id && (allowed || connections.some(g => g.write_paused))
      const path = first.assistant_id ? `/account/assistants/${id}` : `/account/grants/${id}`
      const description = adjustable ? 'Allow changes to my planner'
        : !first.assistant_id ? (allowed ? 'Read and write' : 'Read only')
        : 'Read only. Reconnect and approve changes to allow edits.'
      return <div key={id} className="wrap-anywhere">
        <SettingsRow label={first.client} description={description}>
          {adjustable && <SettingsToggle label={`Allow changes by ${first.client}`} checked={allowed} disabled={busy}
            onChange={enabled => change(path, {
              method: 'PATCH', body: JSON.stringify({ allow_changes: enabled }),
            })} />}
        </SettingsRow>
        <div className="flex items-start justify-between gap-3 px-3.5 pb-2">
          <details className="min-w-0 grow">
            <summary className="cursor-pointer py-3 text-sm">
              {connections.length} {connections.length === 1 ? 'connection' : 'connections'}
            </summary>
            {connections.map(grant => <SettingsRow key={grant.id}
              label={grant.write_paused ? 'Changes paused' : grant.permissions.includes('write') ? 'Read and write' : 'Read only'}
              description={`Connected ${date(grant.created_at)}`}>
              <button className={button} disabled={busy} onClick={() => {
                if (confirm(`Remove only this connection for ${first.client}?`))
                  change(`/account/grants/${grant.id}`, { method: 'DELETE' })
              }}>Revoke access</button>
            </SettingsRow>)}
          </details>
          <button className={destructive} disabled={busy} onClick={() => {
            if (!confirm(`Disconnect ${first.client}? This removes all its listed connections.`)) return
            const listed = new URLSearchParams(connections.map(grant => ['grant', grant.id]))
            change(first.assistant_id ? `${path}?${listed}` : path, { method: 'DELETE' }, id)
          }}>Disconnect</button>
        </div>
      </div>
    })}
    {notice && data && !busy && !error && <p role="status" className="px-4 py-2 text-sm">{notice}</p>}
    <AccountError error={error} reload={reload} />
  </SettingsSection>
}

function AccessSettings() {
  const { data, busy, run, error, reload } = useAccountData<Directory>('/admin/accounts')
  const [email, setEmail] = useState('')
  const invite = (address: string) => fetchVoid('/admin/invitations', { method: 'POST', body: JSON.stringify({ email: address }) })
  function changeStatus(account: Directory['accounts'][number]) {
    const status = account.status === 'active' ? 'suspended' : 'active'
    if (status === 'suspended' && !window.confirm(`Suspend ${account.email}? This immediately blocks access and disconnects Calendar.`)) return
    void run(() => fetchVoid(`/admin/accounts/${encodeURIComponent(account.id)}/status`, { method: 'POST', body: JSON.stringify({ status }) }))
  }
  return <SettingsSection id="settings-access" title="Invitations and accounts" scope="shared"
    description="An invitation lets one Google account join within 30 days. Share the Timebox address yourself.">
    {busy && <p role="status" className="px-4 text-sm">Updating access list…</p>}
    <AccountError error={error} reload={reload} />
    {data && <fieldset className="min-w-0 space-y-2 wrap-anywhere" disabled={busy}>
      <form className="flex flex-wrap gap-2 p-3" onSubmit={event => {
        event.preventDefault()
        void run(async () => { await invite(email.trim()); setEmail('') })
      }}>
        <input type="email" required maxLength={254} className={`${settingsInputClassName} flex-1`} value={email}
          aria-label="Google email address" placeholder="Google email address" onChange={event => setEmail(event.target.value)} />
        <button className={button}>Invite</button>
      </form>
      {data.invitations.map(invitation => <SettingsRow key={invitation.email} label={invitation.email} description={`Invited ${date(invitation.issued_at)}`}>
        <button className={button} onClick={() => void run(() => invite(invitation.email))}>Renew</button>
        <button className={button} onClick={() => void run(() => fetchVoid('/admin/invitations/withdraw', { method: 'POST', body: JSON.stringify({ email: invitation.email }) }))}>Withdraw</button>
      </SettingsRow>)}
      {data.accounts.map(account => <SettingsRow key={account.id} label={account.email}
        description={`${account.provider === 'google' ? 'Google' : account.provider} · ${account.status.replace('_', ' ')} · Registered ${date(account.created_at)} · Last sign-in ${account.last_sign_in_at ? date(account.last_sign_in_at) : 'unknown'}`}>
        {account.id !== plannerSession()!.accountId && ['active', 'suspended'].includes(account.status) &&
          <button className={button} onClick={() => changeStatus(account)}>{account.status === 'active' ? 'Suspend' : 'Reactivate'}</button>}
      </SettingsRow>)}
    </fieldset>}
  </SettingsSection>
}
