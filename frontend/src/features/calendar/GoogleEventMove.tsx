import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiHttpError, fetchJson } from '../../lib/api/client'
import { errorMessage } from '../../lib/errors'
import { zonedLocalDateTimeCandidates, zonedLocalDateTimeToIso } from '../../lib/time'
import type { TimeBlock } from '../../lib/api'

const button = 'min-h-11 rounded-lg border border-outline-variant/40 px-3 text-sm disabled:opacity-50'

export function GoogleEventMove({ block, zone, onChanged }: {
  block: TimeBlock
  zone: string
  onChanged: (message?: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [local, setLocal] = useState('')
  const [occurrence, setOccurrence] = useState<'earlier' | 'later'>()
  const [review, setReview] = useState<{ start: string; preview: string; details: string[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (block.google_calendar?.move === 'needs_consent') {
    return <Link to="/settings#settings-google" className="text-sm underline">Enable Google event moves in Settings</Link>
  }
  if (block.google_calendar?.move !== 'ready' || !block.start_at) return null
  const ambiguous = local && zonedLocalDateTimeCandidates(local, zone).length > 1

  function begin() {
    const clock = new Intl.DateTimeFormat('sv-SE', {
      timeZone: zone, dateStyle: 'short', timeStyle: 'short', hourCycle: 'h23',
    }).format(new Date(block.start_at!)).replace(' ', 'T')
    setLocal(clock)
    setOccurrence(undefined)
    setOpen(true)
  }

  async function submit() {
    setBusy(true)
    setError(null)
    try {
      const start = review?.start ?? zonedLocalDateTimeToIso(local, zone, occurrence)
      const result = await fetchJson<{ message?: string; preview: string; details: string[] }>('/google-calendar/move', {
        method: 'POST',
        body: JSON.stringify({ block_id: block.id, start_at: start, preview: review?.preview }),
      })
      if (review) {
        setReview(null)
        setOpen(false)
        onChanged(result.message)
      } else {
        setReview({ start, preview: result.preview, details: result.details })
      }
    } catch (cause) {
      const message = errorMessage(cause, 'Couldn’t review the Google event move.')
      setError(message)
      if (review) {
        setReview(null)
        onChanged(cause instanceof ApiHttpError ? message : 'Couldn’t verify the move in Google Calendar. Refresh before trying again.')
      }
    } finally {
      setBusy(false)
    }
  }

  if (!open) return <button type="button" className={button} onClick={begin}>Move in Google Calendar</button>
  return <div className="space-y-3 rounded-lg border border-outline-variant/40 p-3 text-sm" aria-busy={busy}>
    {review ? <div aria-live="polite">{review.details.map(detail => <p key={detail}>{detail}</p>)}</div> : <>
      <label className="block">
        New start ({zone})
        <input type="datetime-local" value={local} disabled={busy}
          className="block min-h-11 w-full rounded-lg border border-outline-variant/40 bg-transparent px-2"
          onChange={event => { setLocal(event.target.value); setOccurrence(undefined) }} />
      </label>
      {ambiguous && <label className="block">
        This local time occurs twice
        <select value={occurrence ?? ''} onChange={event => setOccurrence(event.target.value as 'earlier' | 'later')} disabled={busy}>
          <option value="" disabled>Choose an occurrence</option>
          <option value="earlier">Earlier time</option>
          <option value="later">Later time</option>
        </select>
      </label>}
    </>}
    {error && <p role="alert" className="text-error dark:text-error-container">{error}</p>}
    <div className="flex flex-wrap gap-2">
      <button type="button" className={button} disabled={busy} onClick={() => {
        setError(null)
        if (review) setReview(null)
        else setOpen(false)
      }}>{review ? 'Back' : 'Cancel'}</button>
      <button type="button" className={button} disabled={busy || !local || (!!ambiguous && !occurrence)} onClick={() => void submit()}>
        {busy ? 'Checking Google Calendar…' : review ? 'Move in Google Calendar' : 'Review move'}
      </button>
    </div>
  </div>
}
