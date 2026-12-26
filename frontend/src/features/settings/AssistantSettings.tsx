import { useEffect, useState } from 'react'
import { SettingsRow, SettingsStatus, SettingsToggle, settingsInputClassName } from '../../components/SettingsControls'
import { fetchJson } from '../../lib/api/client'
import { post } from '../assistant/assistantStream'

const categories = {
  create: 'Create tasks', edit: 'Edit tasks', complete: 'Complete tasks', trash: 'Move tasks to Trash',
  schedule: 'Schedule blocks', recording: 'Change recorded time', tracking: 'Start or stop tracking', habits: 'Update habits',
}
type Policy = {
  version: number
  mode: 'automatic' | 'ask' | 'custom'
  categories: string[]
  paused_until: string | null
  expanded: boolean
}
const path = '/assistant/preferences'

export function AssistantSettings() {
  const [policy, setPolicy] = useState<Policy>()
  const [busy, setBusy] = useState(false)
  const [issue, setIssue] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    const refresh = () => {
      void fetchJson<Policy>(path, { signal: controller.signal }).then(value => {
        if (!controller.signal.aborted && value?.mode) setPolicy(old => !old || old.version <= value.version ? value : old)
      }).catch(() => { if (!controller.signal.aborted) setIssue('Could not load Assistant settings.') })
    }
    refresh()
    window.addEventListener('focus', refresh, { signal: controller.signal })
    const timer = window.setInterval(refresh, 30000)
    return () => { clearInterval(timer); controller.abort() }
  }, [])
  async function change(update: object) {
    setBusy(true)
    setIssue('')
    try { setPolicy(await fetchJson<Policy>(path, post({ ...update, version: policy?.version }))) }
    catch {
      setIssue('Could not save. Check the latest settings and try again.')
      await fetchJson<Policy>(path).then(setPolicy).catch(() => {})
    } finally { setBusy(false) }
  }
  if (!policy) return <SettingsStatus>{issue || 'Loading settings…'}</SettingsStatus>
  return <>
    <SettingsRow label="Confirm changes" htmlFor="assistant-confirmation"
      description={policy.mode === 'ask' ? 'Review every change before it is saved.' :
        policy.expanded ? 'Automatically save clear, reversible requests affecting up to five items.' :
          'Automatic changes are limited to the actions available on this server.'}>
      <select id="assistant-confirmation" className={settingsInputClassName} disabled={busy}
        value={policy.mode} onChange={event => void change({ mode: event.target.value })}>
        <option value="ask">Always ask</option>
        <option value="automatic">Automatic</option>
        <option value="custom">Custom</option>
      </select>
    </SettingsRow>
    {policy.mode === 'custom' && Object.entries(categories).map(([key, label]) => {
      const enabled = policy.categories.includes(key)
      return <SettingsRow key={key} label={label}>
        <SettingsToggle disabled={busy} label={label} checked={enabled} onChange={allow =>
          void change({ categories: allow ? [...policy.categories, key] : policy.categories.filter(item => item !== key) })} />
      </SettingsRow>
    })}
    {(policy.mode !== 'ask' || policy.paused_until) && <SettingsRow label="Pause automatic changes"
      description={policy.paused_until ? 'Paused until ' + new Date(policy.paused_until).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) :
        'For one hour, prepare changes for review.'}>
      <SettingsToggle checked={!!policy.paused_until} disabled={busy} label="Pause automatic changes" onChange={pause => void change({ pause })} />
    </SettingsRow>}
    {issue && <SettingsStatus>{issue}</SettingsStatus>}
  </>
}
