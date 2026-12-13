import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { fetchJson, fetchVoid } from '../../lib/api/client'
import { errorMessage } from '../../lib/errors'
import { addDaysIso, calendarIsoDateInTimeZone } from '../../lib/time'
import './change-history.css'

const sourceLabels = {
  manual: 'You',
  assistant: 'Assistant',
  quick_tracking: 'Quick Tracking',
  mcp: 'External agent',
  system: 'System',
}

const sourceIcons = { manual: 'person', assistant: 'auto_awesome', quick_tracking: 'bolt', mcp: 'smart_toy', system: 'settings' }
const sources = { '': 'All sources', ...sourceLabels }
const orders = { newest: 'Newest first', oldest: 'Oldest first' }

function LedgerFilter({ label, options, value, onChange }: {
  label: string; options: Record<string, string>; value: string; onChange: (value: string) => void
}) {
  const listId = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const list = useRef<HTMLUListElement>(null)
  const [active, setActive] = useState<number | null>(null)
  const keys = Object.keys(options)
  const selected = keys.indexOf(value)
  const open = active !== null

  useLayoutEffect(() => {
    if (!open) return
    const menu = list.current!
    const position = () => {
      const rect = trigger.current!.getBoundingClientRect()
      const below = window.innerHeight - rect.bottom - 14
      const above = rect.top - 14
      const flip = below < menu.scrollHeight && above > below
      menu.style.width = `${rect.width}px`
      menu.style.left = `${rect.left}px`
      menu.style.maxHeight = `${Math.max(0, flip ? above : below)}px`
      menu.style.top = `${flip ? rect.top - menu.offsetHeight - 6 : rect.bottom + 6}px`
    }
    position()
    window.addEventListener('resize', position)
    window.addEventListener('scroll', position, true)
    return () => {
      window.removeEventListener('resize', position)
      window.removeEventListener('scroll', position, true)
    }
  }, [open])

  useLayoutEffect(() => {
    if (active !== null) list.current?.children[active]?.scrollIntoView?.({ block: 'nearest' })
  }, [active])

  function choose(key: string) {
    setActive(null)
    if (value !== key) onChange(key)
  }

  return <>
    <button type="button" ref={trigger} role="combobox" className="ledger-filter" aria-label={label}
      aria-expanded={open} aria-controls={open ? listId : undefined} aria-activedescendant={open ? `${listId}-${active}` : undefined}
      onBlur={() => setActive(null)} onClick={event => {
        event.currentTarget.focus()
        setActive(open ? null : selected)
      }} onKeyDown={event => {
        if (event.altKey || event.ctrlKey || event.metaKey) return
        const key = event.key
        if (key === 'Escape' && open) setActive(null)
        else if ((key === 'Enter' || key === ' ') && open) choose(keys[active])
        else if (key === 'ArrowDown') setActive(open ? Math.min(active + 1, keys.length - 1) : selected)
        else if (key === 'ArrowUp') setActive(open ? Math.max(active - 1, 0) : selected)
        else if (key === 'Home') setActive(0)
        else if (key === 'End') setActive(keys.length - 1)
        else if (key.length === 1 && key !== ' ') {
          const match = keys.findIndex(option => options[option].toLowerCase().startsWith(key.toLowerCase()))
          if (match !== -1) setActive(match)
        } else return
        event.preventDefault()
        event.stopPropagation()
      }}>
      {options[value]}<span aria-hidden className="material-symbols-outlined">{open ? 'expand_less' : 'expand_more'}</span>
    </button>
    {open && <ul ref={list} id={listId} role="listbox" aria-label={label} className="ledger-options"
      onMouseDown={event => event.preventDefault()}>
      {keys.map((key, index) => <li key={key} id={`${listId}-${index}`} role="option" aria-selected={key === value}
        data-active={index === active} onMouseMove={() => setActive(index)} onClick={() => choose(key)}>
        {options[key]}{key === value && <span aria-hidden className="material-symbols-outlined">check</span>}
      </li>)}
    </ul>}
  </>
}

export type ChangeHistoryEntry = {
  id: number
  occurred_at: string
  source: keyof typeof sourceLabels
  summary: string
  details: string[]
  needs_review: boolean
  review_id: number | null
  attempt_status?: 'failed' | 'uncertain' | 'recorded' | 'information' | null
}

type HistoryPage = { items: ChangeHistoryEntry[]; next_before: number | null }
type RowError = { id: number; message: string }

type HistoryScope = { scope: 'all' | 'pending'; taskId?: never } | { scope: 'task'; taskId: number }
const burstWindowMs = 2 * 60_000
const burstKinds = { 'Time Goal': 'Time Goals', 'Task Type': 'Task Types', Project: 'Projects' }
const dayLabel = new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', weekday: 'short', month: 'short', day: 'numeric' })
const dayWithYear = new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })

function additionKind(item: ChangeHistoryEntry) {
  if (item.needs_review || item.review_id != null || item.attempt_status || item.details.length > 1) return
  return (Object.keys(burstKinds) as (keyof typeof burstKinds)[]).find(kind =>
    item.summary === `Added ${kind}` || item.summary.startsWith(`Added ${kind} `))
}

function historyDays(items: ChangeHistoryEntry[], timezone: string, order: string) {
  const days = new Map<string, ChangeHistoryEntry[][]>()
  for (const item of items) {
    const date = calendarIsoDateInTimeZone(item.occurred_at, timezone)
    const day = days.get(date) ?? []
    days.set(date, day)
    const group = day.at(-1)
    const first = group?.[0]
    const kind = additionKind(item)
    if (group && first && kind && first.source === item.source && additionKind(first) === kind
      && Math.abs(Date.parse(item.occurred_at) - Date.parse(first.occurred_at)) <= burstWindowMs) {
      group.push(item)
    } else day.push([item])
  }
  return [...days].sort(([a], [b]) => order === 'oldest' ? a.localeCompare(b) : b.localeCompare(a))
}

function entityLabel(item: ChangeHistoryEntry) {
  if (item.review_id != null) return 'Actual'
  const kind = /^\w+ (Actual Block|Planned Block|Time Goal|Task Type|Project|Task|Subtask|Habit|Recurring Series)(?= |$)/.exec(item.summary)?.[1]
  return kind === 'Actual Block' ? 'Actual' : kind === 'Planned Block' ? 'Planned' : kind
}

function LedgerSource({ item }: { item: ChangeHistoryEntry }) {
  return <span className="ledger-source"><span className="material-symbols-outlined" aria-hidden>{sourceIcons[item.source]}</span>{sourceLabels[item.source]}</span>
}

function reviewStatus(item: ChangeHistoryEntry) {
  if (item.attempt_status === 'failed') return 'Failed'
  if (item.attempt_status === 'uncertain') return 'Uncertain'
  if (item.needs_review) return 'Needs review'
  if (item.source === 'mcp' || item.review_id != null) return 'Reviewed'
  if (item.source === 'assistant') return 'Confirmed'
}

function LedgerRow({ item, pending, time, children }: {
  item: ChangeHistoryEntry; pending: boolean; time: string; children?: ReactNode
}) {
  const [expanded, setExpanded] = useState(pending)
  const detailId = useId()
  const status = reviewStatus(item)
  const entity = entityLabel(item)
  const summary = <>
    {entity && <span className="ledger-entity" data-entity={entity}>{entity}</span>}
    <span>{item.summary}</span>
  </>
  return <li className="change-history-row">
    <div className="ledger-row">
      <time dateTime={item.occurred_at}>{time}</time>
      {item.details.length > 0 ? <button type="button" className="ledger-summary" aria-expanded={expanded}
        aria-controls={detailId} onClick={() => setExpanded(!expanded)}>
        {summary}
        <span className="ledger-disclosure">
          {item.details.length === 1 ? 'Details' : `${item.details.length} changes`}
          <span className="material-symbols-outlined" aria-hidden>{expanded ? 'expand_less' : 'expand_more'}</span>
        </span>
      </button> : <div className="ledger-summary">{summary}</div>}
      <span className="ledger-meta">
        <LedgerSource item={item} />
        {status && <span className="ledger-status" data-status={status}>{status}</span>}
      </span>
    </div>
    {item.details.length > 0 && <ul id={detailId} className="ledger-detail" role="list" hidden={!expanded}>
      {item.details.map((detail, index) => <li key={index}>{detail}</li>)}
    </ul>}
    {children}
  </li>
}

function LedgerBurst({ items, time }: { items: ChangeHistoryEntry[]; time: Intl.DateTimeFormat }) {
  const [expanded, setExpanded] = useState(false)
  const detailId = useId()
  const first = items[0]
  const kind = additionKind(first)!
  const label = `${items.length} ${burstKinds[kind]}`
  return <li className="change-history-row">
    <div className="ledger-row">
      <time dateTime={first.occurred_at}>{time.format(Date.parse(first.occurred_at))}</time>
      <button type="button" className="ledger-summary" aria-expanded={expanded} aria-controls={detailId}
        onClick={() => setExpanded(!expanded)}>
        <span className="ledger-entity" data-entity={kind}>{label}</span>
        <span>Added {label}</span>
        <span className="ledger-disclosure">
          {expanded ? 'Collapse' : 'Expand'}
          <span className="material-symbols-outlined" aria-hidden>{expanded ? 'expand_less' : 'expand_more'}</span>
        </span>
      </button>
      <LedgerSource item={first} />
    </div>
    <ol id={detailId} className="ledger-burst-list" role="list" hidden={!expanded}>
      {items.map(item => <LedgerRow key={item.id} item={item} pending={false} time={time.format(Date.parse(item.occurred_at))} />)}
    </ol>
  </li>
}

export function ChangeHistory({ timezone, scope, taskId, refreshKey = 0, onOpenReceipt, onReview }: HistoryScope & {
  timezone: string
  refreshKey?: string | number
  onOpenReceipt?: (id: number, needsReview: boolean) => Promise<void>
  onReview?: () => void
}) {
  const [page, setPage] = useState<HistoryPage | null>(null)
  const [source, setSource] = useState('')
  const [order, setOrder] = useState('newest')
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [acknowledging, setAcknowledging] = useState<number | null>(null)
  const [ackError, setAckError] = useState<RowError | null>(null)
  const [openingReceipt, setOpeningReceipt] = useState<number | null>(null)
  const [receiptError, setReceiptError] = useState<RowError | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const acknowledged = useRef(new Set<number>())
  const request = useRef(0)
  const heading = useRef<HTMLElement>(null)
  const pending = scope === 'pending'
  const today = calendarIsoDateInTimeZone(new Date(), timezone)
  const yesterday = addDaysIso(today, -1)
  const time = new Intl.DateTimeFormat(undefined, { timeZone: timezone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })

  const load = useCallback(async (before: number | null = null) => {
    const requestId = ++request.current
    const params = new URLSearchParams({ limit: '50' })
    if (before != null) params.set('before', String(before))
    if (taskId != null) params.set('task_id', String(taskId))
    if (pending) params.set('needs_review', 'true')
    if (source) params.set('source', source)
    if (order !== 'newest') params.set('order', order)
    setLoading(true)
    setLoadError('')
    try {
      const data = await fetchJson<HistoryPage>(`/change-history?${params}`)
      if (requestId !== request.current) return
      setPage(current => {
        const items = new Map((before == null ? [] : current?.items ?? []).map(item => [item.id, item]))
        for (const item of data.items) {
          if (items.has(item.id)) continue
          if (!acknowledged.current.has(item.id)) items.set(item.id, item)
          else if (!pending) items.set(item.id, { ...item, needs_review: false })
        }
        return { items: [...items.values()], next_before: data.next_before }
      })
    } catch (cause) {
      if (requestId === request.current) setLoadError(errorMessage(cause, 'Could not load changes.'))
    } finally {
      if (requestId === request.current) setLoading(false)
    }
  }, [pending, taskId, source, order])

  useEffect(() => {
    void load()
    return () => { request.current += 1 }
  }, [load, refreshKey])

  async function acknowledge(item: ChangeHistoryEntry, button: HTMLButtonElement) {
    if (!window.confirm(`Mark “${item.summary}” reviewed? The change stays in All changes.`)) return
    setAcknowledging(item.id)
    setAckError(null)
    setAnnouncement('')
    try {
      await fetchVoid(`/change-history/${item.id}/acknowledge`, { method: 'POST' })
      acknowledged.current.add(item.id)
      if (document.activeElement === button || document.activeElement === document.body) {
        const toggle = button.closest('li')?.querySelector('button[aria-expanded]')
        if (pending || !item.details.length) heading.current?.focus()
        else if (toggle instanceof HTMLElement) toggle.focus()
      }
      setPage(current => current && { ...current, items: pending ? current.items.filter(row => row.id !== item.id)
        : current.items.map(row => row.id === item.id ? { ...row, needs_review: false } : row) })
      setAnnouncement('External agent change marked reviewed.')
    } catch (cause) {
      setAckError({ id: item.id, message: errorMessage(cause, 'Could not mark this change reviewed. Try again.') })
    } finally {
      setAcknowledging(null)
    }
  }

  async function openReceipt(item: ChangeHistoryEntry) {
    if (!onOpenReceipt || item.review_id == null || openingReceipt !== null) return
    setOpeningReceipt(item.id)
    setReceiptError(null)
    try {
      await onOpenReceipt(item.review_id, item.needs_review)
    } catch (cause) {
      setReceiptError({ id: item.id, message: errorMessage(cause, 'Could not open the tracking receipt. Try again.') })
    } finally {
      setOpeningReceipt(null)
    }
  }

  const count = page?.items.length ?? 0
  const days = historyDays(page?.items ?? [], timezone, order)
  const rememberHeading = (element: HTMLElement | null) => { heading.current = element }
  return <div className="change-history">
    {pending && <h3 className="assistant-review-group-title" ref={rememberHeading} tabIndex={-1}>External agent changes</h3>}
    {!pending && <div className="ledger-tools" ref={rememberHeading} tabIndex={-1}>
      <LedgerFilter label="Changed by" options={sources} value={source} onChange={next => { setPage(null); setSource(next) }} />
      <LedgerFilter label="Sort changes" options={orders} value={order} onChange={next => { setPage(null); setOrder(next) }} />
      {page && <small aria-live="polite">{count}{page.next_before != null ? '+' : ''} {count === 1 && page.next_before == null ? 'entry' : 'entries'}</small>}
    </div>}
    <p className="sr-only" role="status">{announcement}</p>
    {loadError && <div className="change-history-error"><p role="alert">{loadError}</p><button type="button" onClick={() => void load()}>Refresh changes</button></div>}
    {loading && <p role="status" className="change-history-empty">Loading changes…</p>}
    {page && !loading && !loadError && !page.items.length && <p className="change-history-empty">
      {pending ? 'No external agent changes to review.' : source ? 'No changes from this source.' : scope === 'task' ? 'No changes recorded for this task yet.' : 'No changes recorded yet.'}
    </p>}
    {days.map(([date, groups]) => <section key={date} className="ledger-day">
      <h3 className="ledger-day-heading"><time dateTime={date}>
        {date === today ? 'Today · ' : date === yesterday ? 'Yesterday · ' : ''}
        {(date.slice(0, 4) === today.slice(0, 4) ? dayLabel : dayWithYear).format(new Date(`${date}T00:00:00Z`))}
      </time></h3>
      <ol className="change-history-list" role="list">
        {groups.map(items => {
          const item = items[0]
          if (items.length > 1) return <LedgerBurst key={item.id} items={items} time={time} />
          const canAcknowledge = item.source === 'mcp' && item.needs_review
          const hasReceipt = item.review_id != null && !!onOpenReceipt
          const reviewAttempt = item.attempt_status && item.needs_review && onReview
          return <LedgerRow key={item.id} item={item} pending={pending} time={time.format(Date.parse(item.occurred_at))}>
            {(canAcknowledge || hasReceipt || reviewAttempt) && <div className="change-history-actions">
              {canAcknowledge && <button type="button" className="change-history-action" aria-disabled={acknowledging !== null}
                onClick={event => { if (acknowledging === null) void acknowledge(item, event.currentTarget) }}>
                {acknowledging === item.id ? 'Marking reviewed…' : 'Mark reviewed'}
              </button>}
              {reviewAttempt && <button type="button" className="change-history-action" onClick={onReview}>Review commands</button>}
              {hasReceipt && <button type="button" className="change-history-action" aria-haspopup="dialog" aria-disabled={openingReceipt !== null}
                onClick={() => void openReceipt(item)}>{openingReceipt === item.id ? 'Opening receipt…' : 'View receipt'}</button>}
              {ackError?.id === item.id && <p role="alert" className="change-history-error">{ackError.message}</p>}
              {receiptError?.id === item.id && <p role="alert" className="change-history-error">{receiptError.message}</p>}
            </div>}
          </LedgerRow>
        })}
      </ol>
    </section>)}
    {page?.next_before != null && <button type="button" className="change-history-action change-history-earlier" disabled={loading} onClick={() => void load(page.next_before)}>{order === 'oldest' ? 'Later changes' : 'Earlier changes'}</button>}
  </div>
}
