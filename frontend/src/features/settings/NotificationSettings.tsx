import { DeliveryOptions } from './DeliveryOptions'
import { multiUser } from '../../lib/plannerSession'
import { useEffect, useState } from 'react'
import { SettingsRow, SettingsStatus, settingsButtonClassName, settingsInputClassName } from '../../components/SettingsControls'
import { delivery, subscribePush, supported, unsubscribePush, type Delivery } from '../assistant/delivery'

export function NotificationSettings() {
  const [config, setConfig] = useState<Delivery>()
  const [issue, setIssue] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const load = () => { void delivery('join').then(() => delivery('settings')).then(value => {
      if (value?.preview) setConfig(value)
    }).catch(() => setIssue('Could not load notification settings.')) }
    load()
    window.addEventListener('focus', load)
    return () => window.removeEventListener('focus', load)
  }, [])
  async function save(request: Promise<Delivery>) {
    setBusy(true)
    setIssue('')
    try { const next = await request; setConfig(old=>({...next,options:next.options ?? old?.options})) }
    catch { setIssue('Could not save. Check browser permissions and try again.') }
    finally { setBusy(false) }
  }
  const blocked = supported() && Notification.permission === 'denied'
  const explanation = !supported() ? 'This browser does not support push notifications.' :
    blocked ? 'Allow notifications in browser settings. Updates stay in Timebox.' :
    !config?.available ? 'System delivery is unavailable. Updates stay in Timebox.' :
      'Get a notification when Assistant finishes while you’re away.'
  return <>
    <SettingsRow label="Assistant alerts" description={explanation}>
      <button className={settingsButtonClassName} disabled={!config?.available || busy || !supported() || blocked}
        onClick={() => config && void save(config.subscribed ? unsubscribePush() : subscribePush(config, true))}>
        {config?.subscribed ? 'Turn off' : 'Enable'}
      </button>
    </SettingsRow>
    <SettingsRow label="Show previews" htmlFor="delivery-preview" description="Applies to signed-in devices. Private commands stay in Timebox.">
      <select id="delivery-preview" className={settingsInputClassName} disabled={!config || busy} value={config?.preview ?? 'summary'}
        onChange={e => void save(delivery('preview', { preview: e.target.value }))}>
        <option value="full">Full details</option><option value="summary">Summary only</option><option value="hidden">Hidden</option>
      </select>
    </SettingsRow>
    {config?.options && <fieldset disabled={busy} className="min-w-0">
      <DeliveryOptions options={config.options} reminders={multiUser} save={option=>void save(delivery('option',{option}))} />
    </fieldset>}
    {issue && <SettingsStatus>{issue}</SettingsStatus>}
  </>
}
