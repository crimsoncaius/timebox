import { useEffect, useState } from 'react'
import { SettingsRow, settingsButtonClassName, settingsInputClassName } from '../../components/SettingsControls'
import { fetchJson } from '../../lib/api/client'

const path = '/settings/chatgpt'
type Status = {
  enabled: boolean
  pending: boolean
  email?: string
  model?: string
  models: { slug: string, name: string }[]
  error?: string
}

export function ChatGPTSettings() {
  const [status, setStatus] = useState<Status>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (busy || (status && !status.pending)) return
    let active = true
    const timer = setTimeout(() => {
      fetchJson<Status>(path).then(result => {
        if (active) setStatus(result)
      }).catch(() => {
        if (active) setError('Could not check ChatGPT. Reload Settings to try again.')
      })
    }, status ? 1500 : 0)
    return () => { active = false; clearTimeout(timer) }
  }, [status, busy])

  async function update(action: 'connect' | 'disconnect' | 'select', model?: string) {
    setBusy(true)
    setError('')
    const popup = action === 'connect' && window.open('about:blank', '_blank')
    try {
      if (action === 'connect') {
        if (!popup) throw new Error('Allow pop-ups for Timebox to connect ChatGPT.')
        popup.opener = null
        const { url } = await fetchJson<{ url: string }>(path + '/connect', { method: 'POST' })
        popup.location.replace(url)
        setStatus(await fetchJson<Status>(path))
      } else {
        setStatus(await fetchJson<Status>(path, action === 'disconnect'
          ? { method: 'DELETE' }
          : { method: 'PUT', body: JSON.stringify({ model }) }))
      }
    } catch (e) {
      if (popup) popup.close()
      setError(e instanceof Error ? e.message : 'Try again.')
      setStatus(undefined)
    } finally {
      setBusy(false)
    }
  }

  if (!status?.enabled) return error ? <p role="alert" className="p-3 text-sm">{error}</p> : null
  return <section className="space-y-3">
    <SettingsRow label="ChatGPT plan" description={status.model
      ? 'Using ChatGPT plan for Assistant, conversation summaries and Quick Tracking.'
      : 'Use your ChatGPT allowance for Assistant and Quick Tracking. Timebox won’t switch to paid API keys.'}>
      {status.model || status.pending
        ? <button className={settingsButtonClassName} disabled={busy} onClick={() => update('disconnect')}>
            {status.pending ? 'Cancel sign-in' : 'Disconnect'}
          </button>
        : <button className="rounded-full bg-black px-5 py-3 text-sm font-medium text-white dark:bg-white dark:text-black"
            disabled={busy} onClick={() => update('connect')}>Continue with ChatGPT</button>}
    </SettingsRow>
    {status.pending && <p role="status" className="text-sm">Complete sign-in in the new tab.</p>}
    {status.model && <SettingsRow label="Assistant model" htmlFor="chatgpt-model" description={status.email}>
      <select id="chatgpt-model" className={settingsInputClassName} disabled={busy}
        value={status.model} onChange={event => update('select', event.target.value)}>
        {status.models.map(m => <option key={m.slug} value={m.slug}>{m.name}</option>)}
      </select>
    </SettingsRow>}
    {(error || status.error) && <p role="alert" className="text-sm">{error || status.error}</p>}
    <a className="text-sm underline" href="https://chatgpt.com/settings/usage" target="_blank" rel="noreferrer">Manage usage</a>
  </section>
}
