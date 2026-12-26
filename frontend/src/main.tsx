import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { multiUser } from './lib/plannerSession'

if (import.meta.env.MODE === 'activity-review' && import.meta.env.VITE_ACTIVITY_TRACKING_DEV === '1' && 'serviceWorker' in navigator) {
  void navigator.serviceWorker.register('/activity-dev-sw.js').then(async () => {
    const registration = await navigator.serviceWorker.ready
    registration.active?.postMessage({ type: 'cache-shell', urls: [location.origin + '/', location.href,
      ...performance.getEntriesByType('resource').map(entry => entry.name)] })
  }).catch(() => { /* Durable activity storage remains usable in an open page. */ })
} else if ('serviceWorker' in navigator) {
  // Notifications only. This worker has no fetch handler and caches nothing.
  void navigator.serviceWorker.register('/check-in-sw.js').catch(() => { /* Check-ins stay inline. */ })
}

const entry = multiUser ? import('./features/auth/SignedInApp') : import('./App.tsx')
void entry.then(({ default: App }) => {
  createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
})
