import { useState } from 'react'
import { Link } from 'react-router-dom'
import { errorMessage } from '../../lib/errors'
import { ActivitySwitchDialog } from './ActivitySwitchDialog'
import { getActivityRepository } from './activityRepository'

export function QuickTrackingControl() {
  const [open, setOpen] = useState(false)
  const [message, setMessage] = useState('')
  const [feedback, setFeedback] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit() {
    if (busy || !message.trim()) return
    setBusy(true)
    setFeedback('')
    try {
      const unchanged = await getActivityRepository().quickTrack(message.trim())
      if (unchanged) setFeedback(unchanged)
      else { setOpen(false); setMessage('') }
    } catch (error) {
      setFeedback(errorMessage(error, 'Could not interpret this activity. Try again.'))
    } finally { setBusy(false) }
  }

  return <>
    <button type="button" aria-label="Quick Tracking" title="Quick Tracking" className="flex min-h-11 min-w-11 items-center justify-center gap-1.5 rounded-full text-sm hover:bg-surface-container-low sm:px-3 dark:hover:bg-dark-surface-container"
      onClick={() => { setOpen(true); setFeedback('') }}>
      <span className="material-symbols-outlined text-[20px]" aria-hidden>bolt</span><span className="hidden md:inline">Quick Tracking</span>
    </button>
    {open && <ActivitySwitchDialog open title="Quick Tracking" onClose={() => { if (!busy) setOpen(false) }}>
      <form onSubmit={event => { event.preventDefault(); void submit() }} className="space-y-4">
        <label className="block">What are you tracking?
          <input autoFocus required maxLength={4000} value={message} disabled={busy} onChange={event => { setMessage(event.target.value); setFeedback('') }}
            placeholder="Started reading 10 minutes ago" className="mt-2 min-h-12 w-full rounded-lg border border-outline-variant bg-surface px-3 text-base dark:bg-dark-background" />
        </label>
        <p>Describe one activity or say “stop tracking”. This saves immediately and can replace recorded time from the start you give.</p>
        {feedback && <p role="alert">{feedback}</p>}
        <div className="flex items-center justify-between gap-3">
          {!busy && <Link className="underline" onClick={() => setOpen(false)} to="/assistant?view=review">Assistant Review</Link>}
          <button type="submit" disabled={busy || !message.trim()} className="ml-auto min-h-11 rounded-lg bg-accent px-4 text-on-accent disabled:opacity-50 dark:bg-accent-dark dark:text-on-accent-dark">{busy ? 'Checking…' : 'Apply tracking'}</button>
        </div>
      </form>
    </ActivitySwitchDialog>}
  </>
}
