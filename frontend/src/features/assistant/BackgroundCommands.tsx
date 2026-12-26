import { interacted } from './notifications'
import { useEffect, useRef, useState } from 'react'
import { fetchJson, fetchVoid } from '../../lib/api/client'
import { getActivityRepository } from '../activity/activityRepository'
import { post } from './assistantStream'
import { commandsChanged, refreshCommands, type Command } from './commands'
import './background-commands.css'

const path = '/assistant/commands'
const pending = (item: Command) => item.status === 'queued' || item.status === 'running'

export function BackgroundCommands({ view, onResult }: {
  view: (item: Command) => void
  onResult: (item: Command) => void
}) {
  const [items, setItems] = useState<Command[]>([])
  const [expanded, setExpanded] = useState(false)
  const [paused, setPaused] = useState(false)
  const [deferred, setDeferred] = useState(false)
  const [issue, setIssue] = useState('')
  const delivered = useRef(new Set<string>())
  const active = items.filter(pending)
  const results = items.filter(item => !pending(item) && !item.suppress_banner && !item.private && item.status !== 'stopped' &&
    (item.surface !== 'quick' || item.tracking_result?.undo_available))
  const first = results[0]
  const current = first?.run_id
  const duration = first?.duration ?? 5

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const seen = new Set<string>()
    let timer: number
    let checking = false
    let again = false
    async function refresh() {
      clearTimeout(timer)
      if (document.hidden || signal.aborted) return
      if (checking) { again = true; return }
      checking = true
      let delay = 15000
      try {
        const response = await fetchJson<Command[]>(path, { signal })
        if (signal.aborted || !Array.isArray(response)) return
        const list = response.filter(item => !delivered.current.has(item.run_id))
        setItems(list)
        if (list.some(pending)) delay = 900
        else setExpanded(false)
        for (const item of list) {
          if (pending(item) || seen.has(item.run_id)) continue
          seen.add(item.run_id)
          onResult(item)
          if (item.private || item.status === 'stopped' || (item.surface === 'quick' && !item.tracking_result?.undo_available)) {
            void fetchVoid(`${path}/${item.run_id}/delivered`, post({})).catch(() => seen.delete(item.run_id))
          }
        }
      } catch { /* Next focus or poll reconciles an interrupted connection. */ }
      finally {
        checking = false
        if (!signal.aborted) timer = window.setTimeout(refresh, again ? 100 : delay)
        again = false
      }
    }
    let dragging = false
    function checkInput() {
      setDeferred(document.hidden || dragging || !!document.activeElement?.matches('input,textarea,[contenteditable=true]'))
    }
    timer = window.setTimeout(refresh, 500)
    window.addEventListener(commandsChanged, refresh, { signal })
    document.addEventListener('visibilitychange', refresh, { signal })
    document.addEventListener('visibilitychange', checkInput, { signal })
    document.addEventListener('focusin', checkInput, { signal })
    document.addEventListener('focusout', () => queueMicrotask(checkInput), { signal })
    document.addEventListener('dragstart', () => { dragging = true; checkInput() }, { signal })
    document.addEventListener('dragend', () => { dragging = false; checkInput() }, { signal })
    return () => { controller.abort(); clearTimeout(timer) }
  }, [onResult])

  function dismiss(id: string) {
    delivered.current.add(id)
    setItems(items => items.filter(item => item.run_id !== id))
    setPaused(false)
    setIssue('')
    void fetchVoid(`${path}/${id}/delivered`, post({})).catch(() => delivered.current.delete(id))
  }

  useEffect(() => {
    if (!current || paused || deferred || issue || expanded) return
    if (!duration) return
    const delay = 1000 * (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 10 : duration)
    const timer = setTimeout(() => dismiss(current), delay)
    return () => clearTimeout(timer)
  }, [current, duration, paused, deferred, issue, expanded])

  async function stop(list: Command[]) {
    if (list.length > 1 && !window.confirm('Stop all running and queued commands?')) return
    try {
      await Promise.all(list.map(item => fetchVoid(`${path}/${item.run_id}/stop`, post({}))))
      refreshCommands()
    } catch { setIssue('Could not stop the command. Check its status in Assistant.') }
  }

  async function undo(item: Command) {
    setPaused(true)
    const source = item.surface === 'quick' ? 'quick-tracking' : 'runs'
    try {
      await fetchJson(`/assistant/${source}/${item.run_id}/undo`, post({}))
      dismiss(item.run_id)
      void getActivityRepository().refresh().catch(() => {})
    } catch { setIssue('Could not undo. View the latest result before making another change.') }
  }

  return <aside className="assistant-work" aria-label="Assistant activity">
    {expanded && active.length > 0 && <section>
      {active.map(item => <div className="assistant-work-row" key={item.run_id}>
        <div><strong>{item.private ? 'Private command' : item.question}</strong><small>{item.step}</small></div>
        <button disabled={item.stop_requested} onClick={() => void stop([item])}>Stop</button>
      </div>)}
      {active.length > 1 && <button onClick={() => void stop(active)}>Stop all</button>}
    </section>}
    {first && !expanded && !deferred && <section key={current} onClickCapture={() => window.dispatchEvent(new CustomEvent(interacted, { detail: current }))} onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)} onFocus={() => setPaused(true)}
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setPaused(false) }}>
      <div className="assistant-work-row">
        <strong>{first.status === 'interrupted' ? 'Assistant needs attention' : 'Assistant'}{results.length > 1 && ` · ${results.length} results`}</strong>
        <button aria-label="Dismiss result" onClick={() => dismiss(first.run_id)}>×</button>
      </div>
      <p role="status">{first.summary}</p>
      <button onClick={() => { dismiss(first.run_id); view(first) }}>{(first.summary?.length ?? 0) > 160 ? 'Read more' : 'View'}</button>
      {first.tracking_result?.status === 'recorded' && first.tracking_result.undo_available && !issue &&
        <button onClick={() => void undo(first)}>Undo</button>}
    </section>}
    {issue && <section role="alert">{issue} <button onClick={() => setIssue('')}>Dismiss</button></section>}
    {active.length > 0 && <button className="assistant-work-toggle" aria-expanded={expanded}
      aria-label={`Assistant progress, ${active.length} active`} onClick={() => setExpanded(!expanded)}>
      <span>{active.length}</span>{!expanded && active[0].elapsed_seconds >= 10 && active[0].step}
    </button>}
  </aside>
}
