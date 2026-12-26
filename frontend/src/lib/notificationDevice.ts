const storageKey = 'timebox:assistant:delivery'
type Device = { installation: string; binding: string; owner: string; platform: 'web'; wantsAlerts?: boolean }
export const pushScope = '/assistant-delivery/'
export function storedDevice(): Device | undefined {
  try { return JSON.parse(localStorage.getItem(storageKey) || 'null') ?? undefined } catch { return undefined }
}
export function deviceFor(owner: string): Device {
  const previous = storedDevice()
  if (previous?.owner === owner) return previous
  const device: Device = { installation: previous?.installation ?? crypto.randomUUID(), binding: crypto.randomUUID(), owner, platform: 'web' }
  localStorage.setItem(storageKey, JSON.stringify(device))
  return device
}

export function setAlertPreference(binding: string, wantsAlerts: boolean) {
  const device = storedDevice()
  if (device?.binding === binding) localStorage.setItem(storageKey, JSON.stringify({ ...device, wantsAlerts }))
}

export function clearDevice(owner: string, bearer: string) {
  const device = storedDevice()
  if (!device || device.owner !== owner) return
  localStorage.setItem(storageKey, JSON.stringify({ ...device, owner: '', binding: '', wantsAlerts: false }))
  if ('serviceWorker' in navigator) {
    void navigator.serviceWorker.getRegistration(pushScope).then(reg => {
      if (reg?.scope.endsWith(pushScope)) reg.active?.postMessage({ type: 'clear', binding: device.binding })
    }).catch(() => {})
  }
  if (bearer) void fetch((import.meta.env.VITE_API_BASE_URL || '/api') + '/assistant/delivery', {
    method: 'POST', keepalive: true, redirect: 'error',
    headers: { 'Content-Type': 'application/json', 'X-Timebox-Platform': 'web', 'X-Timebox-Protocol': 'activity-online-v1', Authorization: 'Bearer ' + bearer },
    body: JSON.stringify({ installation: device.installation, binding: device.binding, action: 'revoke', platform: 'web' }),
  }).catch(() => {})
}
