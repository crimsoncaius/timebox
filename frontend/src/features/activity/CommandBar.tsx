import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { errorMessage } from '../../lib/errors'
import { ActivitySwitchDialog } from './ActivitySwitchDialog'
import { getActivityRepository } from './activityRepository'

type Page = { label: string; icon: string; to: string }

export function CommandBar({ pages }: { pages: Page[] }) {
  const [searching, setSearching] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)
  const [message, setMessage] = useState('')
  const [feedback, setFeedback] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    function search(event: KeyboardEvent) {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.altKey || event.shiftKey || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k') return
      if (trigger.current?.closest('[inert]') || document.querySelector('dialog[open], [role="dialog"][aria-modal="true"]')) return
      event.preventDefault()
      setSearching(true)
    }
    window.addEventListener('keydown', search)
    return () => window.removeEventListener('keydown', search)
  }, [])

  function track(query: string) {
    setSearching(false)
    if (query) setMessage(query)
    setFeedback('')
    setOpen(true)
  }

  async function submit() {
    if (busy || !message.trim()) return
    setBusy(true)
    setFeedback('')
    try {
      const unchanged = await getActivityRepository().quickTrack(message.trim())
      if (unchanged) setFeedback(unchanged)
      else { setOpen(false); setMessage('') }
    } catch (error) {
      if (error instanceof Error && error.message.startsWith('Saved on this device')) setMessage('')
      setFeedback(errorMessage(error, 'Could not interpret this activity. Try again.'))
    } finally { setBusy(false) }
  }

  return <>
    <button ref={trigger} type="button" aria-label="Search or jump" aria-keyshortcuts="Control+k Meta+k" title="Search or jump (Ctrl/⌘ K)" aria-haspopup="dialog"
      className="mr-auto flex size-11 shrink-0 items-center justify-center gap-2 rounded-lg text-sm text-on-surface-variant hover:bg-surface-container sm:h-9 sm:w-48 sm:bg-surface-container-low sm:px-3 lg:w-64" onClick={() => setSearching(true)}>
      <span className="material-symbols-outlined" aria-hidden>search</span><span className="mr-auto hidden sm:inline">Search or jump…</span><kbd className="hidden text-xs sm:inline">{navigator.platform.includes('Mac') ? '⌘K' : 'Ctrl K'}</kbd>
    </button>
    {searching && <CommandPalette pages={pages} close={() => setSearching(false)} track={track} />}
    <button type="button" aria-label="Quick Tracking" title="Quick Tracking" className="hidden size-11 shrink-0 items-center justify-center rounded-full hover:bg-surface-container sm:flex" onClick={() => track('')}>
      <span className="material-symbols-outlined text-[20px]" aria-hidden>bolt</span>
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

function CommandPalette({ pages, close, track }: { pages: Page[]; close: () => void; track: (query: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [failure, setFailure] = useState('')
  const repository = getActivityRepository()
  const { snapshot, busy } = useSyncExternalStore(repository.subscribe, repository.getSnapshot)
  const plan = !snapshot?.current && repository.currentPlan()
  const term = query.trim().toLowerCase()
  const matches = (label: string) => label.toLowerCase().includes(term)
  const results = pages.filter(page => matches(page.label === 'Day' ? 'Day Today' : page.label))
  const row = 'flex min-h-11 w-full items-center gap-3 rounded-lg px-3 text-left hover:bg-surface-container-low focus-visible:bg-accent/10 focus-visible:outline-accent'
  useEffect(() => {
    const panel = dialog.current!
    panel.showModal()
    return () => panel.close()
  }, [])
  async function startPlan() {
    if (!plan || repository.currentPlan()?.id !== plan.id) {
      setFailure('The plan changed. Check Day before starting.')
      return
    }
    if (await repository.command('start')) close()
    else setFailure(repository.getSnapshot().error || 'Could not start tracking.')
  }
  return <dialog ref={dialog} aria-label="Search or jump" onCancel={close} onClick={event => { if (event.target === dialog.current) close() }}
    className="mx-auto mt-[10dvh] max-h-[80dvh] w-[min(32rem,94vw)] rounded-xl border border-outline-variant/50 bg-surface text-sm text-on-surface shadow-xl backdrop:bg-black/25"
    onKeyDown={event => {
      if (!['ArrowUp', 'ArrowDown'].includes(event.key) || event.nativeEvent.isComposing) return
      const items = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('input, a, button:enabled:not([aria-label="Close search"])'))
      const index = items.indexOf(document.activeElement as HTMLElement)
      event.preventDefault()
      items[(index + (event.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length].focus()
    }}>
    <div className="p-2">
      <div className="sticky -top-2 flex items-center border-b border-outline-variant/50 bg-surface">
        <input autoFocus aria-label="Search commands and pages" value={query} maxLength={4000} onChange={event => setQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key !== 'Enter' || event.nativeEvent.isComposing) return
            event.preventDefault()
            const destination = results[0]?.to ?? (matches('New task') ? '/battle-plan?new=task' : null)
            if (term && destination) {
              close()
              navigate(destination)
            }
          }} placeholder="Search commands and pages" className="min-w-0 flex-1 rounded-lg p-3 text-base" />
        <button aria-label="Close search" className="size-11 text-xs" onClick={close}>Esc</button>
      </div>
      {plan && matches('Start tracking current planned block') && <button className={row} disabled={busy} onClick={() => void startPlan()}>
        <span className="material-symbols-outlined text-done" aria-hidden>play_arrow</span>Start tracking current planned block
      </button>}
      {failure && <p role="alert" className="px-3 text-error">{failure}</p>}
      {matches('New task') && <Link className={row} to="/battle-plan?new=task" onClick={close}><span className="material-symbols-outlined" aria-hidden>add</span>New task</Link>}
      <button className={row} onClick={() => track(query.trim())}><span className="material-symbols-outlined" aria-hidden>bolt</span><span className="truncate">{term ? `Review tracking for “${query.trim()}”` : 'Quick Tracking'}</span></button>
      <nav aria-label="Matching pages" className="border-t border-outline-variant/50 pt-1">
        {results.map(page => <Link key={page.to} className={row} to={page.to} onClick={close}><span className="material-symbols-outlined" aria-hidden>{page.icon}</span>{page.label}</Link>)}
        {!results.length && <p role="status" className="p-3 text-on-surface-variant">No matching pages</p>}
      </nav>
    </div>
  </dialog>
}
