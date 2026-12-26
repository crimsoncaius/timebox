import { useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { fetchJson } from '../../lib/api/client'
import { getActivityRepository } from '../activity/activityRepository'
import { AssistantQuestion } from './AssistantQuestion'
import { post } from './assistantStream'
import { commandsChanged, refreshCommands } from './commands'
import { delivery, checkedAction, observeDelivery, reconcileSystem, type Tap } from './delivery'
import { storedDevice } from '../../lib/notificationDevice'
import { capturedTime, changed, pendingLocal, reconcileLocal, editLocal } from './localCommands'
import { Bell, destination, interacted, openExchange, type Inbox, type Notice } from './notifications'
import './notifications.css'

const path = '/assistant/notifications'
const icon = (name: string) => (
  <span className="material-symbols-outlined" aria-hidden>
    {name}
  </span>
)

export function NotificationBell() {
  const bell = useContext(Bell)
  if (!bell) return null
  const { toggle, open, unread, attention } = bell
  const label = unread ? `, ${unread} unread` : attention ? ', needs attention' : ''
  return (
    <button
      className="notification-bell"
      title="Notifications"
      aria-label={'Notifications' + label}
      aria-expanded={open}
      onClick={toggle}
    >
      {icon('notifications')}
      {(unread > 0 || attention) && (
        <span aria-hidden className="notification-badge">
          {unread || ''}
        </span>
      )}
    </button>
  )
}

type Act = (action: string, items: Notice[], message?: string) => Promise<void>

export function NotificationCentre({ children }: { children: ReactNode }) {
  const location = useLocation()
  const navigate = useNavigate()
  const [data, setData] = useState<Inbox>()
  const [local, setLocal] = useState(pendingLocal)
  useEffect(() => {
    const update = () => setLocal(pendingLocal())
    window.addEventListener(changed, update)
    window.addEventListener('storage', update)
    return () => {
      window.removeEventListener(changed, update)
      window.removeEventListener('storage', update)
    }
  }, [])
  const [tap, setTap] = useState<Tap>()
  const [offline, setOffline] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const panel = useRef<HTMLElement>(null)
  const position = useRef(0)
  const open = !!location.state?.notifications && data?.enabled !== false
  const items = data?.items ?? []
  const unread = items.filter((item) => item.unread)
  const running = items.filter((item) => item.actions.includes('stop'))
  const recent = items.filter((item) => item.section === 'recent')

  const receive = useCallback((response: Inbox) => {
    if (!Array.isArray(response?.items)) return
    void reconcileLocal(response.anchor)
    setData((old) => (old && response.enabled && old.revision > response.revision ? old : response))
    setOffline(false)
  }, [])

  useEffect(
    () =>
      observeDelivery(async (tap) => {
        try {
          const latest = await fetchJson<Inbox>(path)
          if (tap.binding !== storedDevice()?.binding) return
          receive(latest)
          const reminder = latest.links?.find((n) => n.id === tap.id && n.version === tap.version)
          const pathToTarget = reminder && destination(reminder.targets[0])
          if (pathToTarget) {
            void navigate(pathToTarget)
            return
          }
          setTap(tap)
        } catch {
          setOffline(true)
          setTap({ ...tap, action: 'view' })
        }
      }),
    [receive, navigate],
  )
  useEffect(() => {
    if (data?.enabled) reconcileSystem(data)
  }, [data])

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    let timer: number
    async function refresh() {
      clearTimeout(timer)
      if (signal.aborted || document.hidden) return
      try {
        const response = await fetchJson<Inbox>(path, { signal })
        if (!signal.aborted) receive(response)
      } catch {
        if (!signal.aborted) setOffline(true)
      }
      if (!signal.aborted) {
        clearTimeout(timer)
        timer = window.setTimeout(refresh, 2300)
      }
    }
    document.addEventListener('visibilitychange', refresh, { signal })
    window.addEventListener(commandsChanged, refresh, { signal })
    window.addEventListener('online', refresh, { signal })
    void refresh()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [receive, open])

  const act: Act = useCallback(
    async (action, rows, message) => {
      if (!rows.length) return
      if (action !== 'read') {
        setBusy(true)
        setError('')
      }
      try {
        const run_id = ['reply', 'cancel', 'retry', 'revise', 'use_provider'].includes(action)
          ? crypto.randomUUID()
          : undefined
        const response = await fetchJson<Inbox>(
          path,
          post({
            action,
            items: rows.map(({ id, version }) => ({ id, version })),
            message,
            run_id,
          }),
        )
        receive(response)
        if (['undo', 'undo_selected', 'apply_group'].includes(action))
          void getActivityRepository()
            .refresh()
            .catch(() => {})
        if (action !== 'read') refreshCommands()
      } catch {
        if (action === 'read') setOffline(true)
        else {
          setError('Could not complete this action. The result may have changed.')
          refreshCommands()
        }
      } finally {
        if (action !== 'read') setBusy(false)
      }
    },
    [receive],
  )

  useEffect(() => {
    async function read(event: Event) {
      const run = (event as CustomEvent).detail
      let item = unread.find((row) => row.run_id === run)
      if (!item) {
        const response = await fetchJson<Inbox>(path).catch(() => undefined)
        item = response?.items?.find((row) => row.run_id === run && row.unread)
      }
      if (item) await act('read', [item])
    }
    window.addEventListener(interacted, read)
    return () => window.removeEventListener(interacted, read)
  }, [act, unread])

  useLayoutEffect(() => {
    if (!open) return
    const origin = document.activeElement
    if (panel.current) {
      panel.current.scrollTop = position.current
      panel.current.focus({ preventScroll: true })
    }
    return () => {
      if (origin instanceof HTMLElement) origin.focus({ preventScroll: true })
    }
  }, [open])

  useEffect(() => {
    if (!tap || !data || tap.binding !== storedDevice()?.binding) return
    if (!open) {
      void navigate(location, { state: { ...location.state, notifications: true } })
      return
    }
    const row = data.items.find((n) => n.id === tap.id)
    const action = checkedAction(tap, row, storedDevice()?.binding ?? '')
    const node = Array.from(panel.current?.querySelectorAll<HTMLElement>('[data-notice]') ?? []).find(
      (n) => n.dataset.notice === tap.id,
    )
    node?.scrollIntoView?.({ block: 'center' })
    if (row && action === 'reply') node?.querySelector<HTMLButtonElement>('[data-reply]')?.click()
    else if (
      row &&
      action &&
      window.confirm((action === 'undo' ? 'Undo this change?' : 'Retry this command?') + '\n' + row.title)
    ) {
      void act(action, [row])
    } else if (!row || row.version !== tap.version) {
      setError('This notification changed. Review the latest details.')
    }
    setTap(undefined)
  }, [tap, data, open, act, location, navigate])

  const toggle = () =>
    open ? navigate(-1) : navigate(location, { state: { ...location.state, notifications: true } })
  const bell =
    data?.enabled === false
      ? null
      : {
          open,
          toggle,
          unread: unread.length,
          attention: local.length > 0 || items.some((item) => item.section === 'attention'),
        }
  const groups = new Map<string, Notice[]>()
  for (const item of items) {
    if (!groups.has(item.group)) groups.set(item.group, [])
    groups.get(item.group)!.push(item)
  }
  return (
    <Bell.Provider value={bell}>
      {children}
      {!offline && !open && <ScheduledBanner data={data} review={toggle} act={act} />}
      {!open &&
        !offline &&
        recent.filter((item) => item.unread).map((item) => <VisibleOutcome key={item.id} row={item} act={act} />)}
      <aside
        hidden={!open}
        className="notification-centre"
        ref={panel}
        tabIndex={-1}
        aria-label="Notifications"
        onScroll={(event) => {
          if (open) position.current = event.currentTarget.scrollTop
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape') void toggle()
        }}
      >
        <header>
          <h2>Notifications</h2>
          <button disabled={offline || !unread.length} onClick={() => void act('read', unread)}>
            Read all
          </button>
          <button
            aria-label="Notification settings"
            onClick={() => void navigate('/settings#settings-notifications')}
          >
            {icon('settings')}
          </button>
          <button aria-label="Close notifications" onClick={() => void toggle()}>
            {icon('close')}
          </button>
        </header>
        {(offline || error) && (
          <div role="alert">
            {error || 'Unable to refresh notifications. Check your connection.'}
            <button
              onClick={() => {
                setError('')
                refreshCommands()
              }}
            >
              {error ? 'View current state' : 'Retry'}
            </button>
          </div>
        )}
        {!!local.length && (
          <section>
            <h3>
              Saved on this device<span>{local.length}</span>
            </h3>
            {local.map((row) => (
              <article key={row.body.run_id}>
                <div>
                  <strong>
                    {row.state === 'expired' ? 'Expired' : row.state ? 'Review' : 'Waiting for connection'}
                  </strong>
                  <p>{row.body.message}</p>
                  <time>{capturedTime(row.capture)}</time>
                  {row.reason && <p>{row.reason}</p>}
                  <fieldset>
                    <button
                      onClick={() => {
                        const text = window
                          .prompt(
                            row.state ? 'Review and send with the current time' : 'Edit queued command',
                            row.body.message,
                          )
                          ?.trim()
                        if (text && text.length <= 4000) editLocal(row, text)
                      }}
                    >
                      {row.state ? 'Review and send' : 'Edit'}
                    </button>
                    <button onClick={() => editLocal(row)}>Cancel</button>
                  </fieldset>
                </div>
              </article>
            ))}
          </section>
        )}
        {!offline && !local.length && !items.length && (
          <p role="status">{data ? 'No notifications yet' : 'Loading notifications…'}</p>
        )}
        {Array.from(groups, ([name, rows]) => (
          <section key={name}>
            <h3>
              {name}
              {rows[0].section !== 'recent' && <span>{rows.length}</span>}
              {['retry_all', 'cancel_all']
                .filter((action) => rows.every((r) => r.actions.includes(action)))
                .map((action) => {
                  const label = action === 'retry_all' ? 'Retry all' : 'Cancel all'
                  return (
                    <button
                      key={action}
                      disabled={busy || offline}
                      onClick={() => {
                        if (
                          window.confirm(
                            label +
                              ' ' +
                              rows.length +
                              ' commands?' +
                              (action === 'retry_all' ? ' This may use your AI allowance.' : ''),
                          )
                        )
                          void act(action, rows)
                      }}
                    >
                      {label}
                    </button>
                  )
                })}
              {rows[0].section === 'running' && running.length > 1 && (
                <button
                  disabled={busy || offline}
                  onClick={() => {
                    if (window.confirm('Stop all running and queued commands? Saved changes will stay.'))
                      void act('stop_all', running)
                  }}
                >
                  Stop all
                </button>
              )}
            </h3>
            <div>
              {rows.map((row) => (
                <Entry key={row.id} row={row} active={open && !offline} act={act} busy={busy || offline} />
              ))}
            </div>
          </section>
        ))}
        {!!recent.length && (
          <button disabled={busy || offline} onClick={() => void act('clear', recent)}>
            Clear completed
          </button>
        )}
      </aside>
    </Bell.Provider>
  )
}

// Consume routine feedback only while its specific transcript exchange is onscreen.
function VisibleOutcome({ row, act }: { row: Notice; act: Act }) {
  const location = useLocation()
  const target = useCallback(() => document.querySelector('[data-exchange="' + row.run_id + '"]'), [row.run_id])
  useReadOnView(row, location.pathname === '/assistant', act, target)
  return null
}

function useReadOnView(row: Notice, active: boolean, act: Act, target: () => Element | null) {
  const current = useRef(row)
  useLayoutEffect(() => {
    current.current = row
  })
  useEffect(() => {
    const el = target()
    if (!active || !row.unread || !el || !window.IntersectionObserver) return
    let timer: number
    let visible = false
    function observe() {
      clearTimeout(timer)
      if (visible && !document.hidden) timer = window.setTimeout(() => void act('read', [current.current]), 1000)
    }
    const observer = new IntersectionObserver(
      ([entry]) => {
        visible = entry.intersectionRatio >= 0.5
        observe()
      },
      { threshold: 0.5, rootMargin: '-60px 0px 0px' },
    )
    observer.observe(el)
    document.addEventListener('visibilitychange', observe)
    return () => {
      clearTimeout(timer)
      observer.disconnect()
      document.removeEventListener('visibilitychange', observe)
    }
  }, [active, row.unread, row.version, act, target])
}

function Entry({ row, active, act, busy }: { row: Notice; active: boolean; act: Act; busy: boolean }) {
  const navigate = useNavigate()
  const [expanded, setExpanded] = useState(false)
  const [resolving, setResolving] = useState(false)
  const [selection, setSelection] = useState<string[]>([])
  const [edit, setEdit] = useState(false)
  const [replying, setReplying] = useState(false)
  const node = useRef<HTMLElement>(null)
  const targetNode = useCallback(() => node.current, [])
  useReadOnView(row, active, act, targetNode)

  const conversation = () => {
    window.dispatchEvent(new CustomEvent(openExchange, { detail: row }))
    void navigate('/assistant')
  }
  const target = row.targets.length === 1 && destination(row.targets[0])
  function view() {
    if (target && row.source === 'reminder') {
      void fetchJson<Inbox>(path)
        .then((data) => {
          const current = data.links?.find((n) => n.id === row.id && n.version === row.version)
          if (current && destination(current.targets[0]) === target) void navigate(target)
          else refreshCommands()
        })
        .catch(() => refreshCommands())
    } else if (target) void navigate(target)
    else if (row.targets.length || row.status === 'failed' || !row.conversation_id) setExpanded(!expanded)
    else conversation()
  }
  const call = (action: string, message?: string) => void act(action, [row], message)
  const question = row.question
  const labels: Record<string, string> = {
    check_status: 'Check status',
    stop: 'Stop',
    undo: row.targets.length > 1 ? 'Undo all' : 'Undo',
    resolve: 'Acknowledge',
    retry: row.status === 'expired' ? 'Try again' : (row.recovery?.label ?? 'Retry'),
  }
  return (
    <article
      data-notice={row.id}
      ref={node}
      onClickCapture={() => {
        if (row.unread) call('read')
      }}
    >
      <div className="notification-symbol">
        {icon(
          row.section === 'running'
            ? 'schedule'
            : row.section === 'attention'
              ? 'auto_awesome'
              : row.status === 'undone'
                ? 'undo'
                : 'check_circle',
        )}
      </div>
      <div>
        <button className="notification-body" onClick={view}>
          <strong>{question?.prompt || row.title}</strong>
          <span>
            {row.unread && <i aria-label="Unread" />} {row.time}
          </span>
          <span
            style={{ whiteSpace: 'pre-line' }}
            className={expanded || row.actions.includes('dismiss_group') ? '' : 'line-clamp-3'}
          >
            {question ? row.title : row.detail}
          </span>
        </button>
        <fieldset disabled={busy} key={row.run_id}>
          {row.actions.includes('apply_group') && <button onClick={() => call('apply_group')}>Apply all</button>}
          {row.actions.includes('dismiss_group') && <button onClick={() => call('dismiss_group')}>Dismiss</button>}
          {!!row.undo_options?.length && (
            <div className="grid w-full gap-2">
              {row.undo_options.map((option) => (
                <label key={option.key} className="flex gap-2">
                  <input
                    type="checkbox"
                    checked={option.safe && selection.includes(option.key)}
                    disabled={!option.safe}
                    onChange={(event) =>
                      setSelection(
                        event.target.checked
                          ? [...selection, option.key]
                          : selection.filter((id) => id !== option.key),
                      )
                    }
                  />
                  {option.label}
                  {!option.safe && ' · Changed'}
                </label>
              ))}
              {row.actions.includes('undo_selected') && (
                <button disabled={!selection.length} onClick={() => call('undo_selected', selection.join(','))}>
                  Undo selected
                </button>
              )}
            </div>
          )}
          {question && (
            <>
              <AssistantQuestion
                question={{ ...question, options: question.options ?? [] }}
                reply={(text) => (text === 'Cancel request' ? call('cancel') : call('reply', text))}
              />
              {!replying ? (
                <button data-reply onClick={() => setReplying(true)}>
                  Reply
                </button>
              ) : (
                <form
                  onSubmit={(event) => {
                    event.preventDefault()
                    const text = String(new FormData(event.currentTarget).get('reply')).trim()
                    if (text) call('reply', text)
                  }}
                >
                  <input required aria-label="Reply" name="reply" placeholder="Your reply" />
                  <button>Send</button>
                </form>
              )}
            </>
          )}
          {(row.actions.includes('edit') || row.actions.includes('revise')) &&
            (edit ? (
              <form
                onSubmit={(event) => {
                  event.preventDefault()
                  const text = String(new FormData(event.currentTarget).get('edit')).trim()
                  if (text) {
                    call(row.actions.includes('edit') ? 'edit' : 'revise', text)
                    setEdit(false)
                  }
                }}
              >
                <input required maxLength={4000} aria-label="Edit request" name="edit" defaultValue={row.title} />
                <button>{row.actions.includes('edit') ? 'Save' : 'Retry'}</button>
                <button type="button" onClick={() => setEdit(false)}>
                  Cancel
                </button>
              </form>
            ) : (
              <button onClick={() => setEdit(true)}>
                {['Review conflict', 'Review and retry'].includes(row.recovery?.label ?? '')
                  ? row.recovery?.label
                  : 'Edit'}
              </button>
            ))}
          {row.actions.includes('cancel_group') && (
            <button
              onClick={() => {
                if (window.confirm('Cancel all requests waiting for this one?')) call('cancel_group')
              }}
            >
              Cancel all
            </button>
          )}
          {target && <button onClick={view}>View</button>}
          {!!row.remaining?.length && (
            <>
              <button aria-expanded={resolving} onClick={() => setResolving(!resolving)}>
                Resolve remaining ({row.remaining.length})
              </button>
              {resolving &&
                row.remaining.map((task) => (
                  <button key={task.id} onClick={() => navigate(destination(task)!)}>
                    {task.name}
                  </button>
                ))}
            </>
          )}
          {(row.targets.length > 1 ||
            row.status === 'partial' ||
            row.status === 'failed' ||
            row.detail.length > 120) && (
            <button aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
              {expanded ? 'Less' : 'Details'}
            </button>
          )}
          {expanded &&
            row.targets.map((item, index) => {
              const path = destination(item)
              return (
                <button key={index} disabled={!path} onClick={() => path && navigate(path)}>
                  {item.name}
                  {item.date && ' · ' + item.date}
                </button>
              )
            })}
          {row.recovery?.label === 'Reconnect' && <button onClick={() => navigate('/settings')}>Reconnect</button>}
          {row.actions.includes('use_provider') && (
            <button
              onClick={() => {
                if (window.confirm('Retry using ' + row.recovery?.provider + '? This may use your AI allowance.'))
                  call('use_provider', row.recovery?.provider)
              }}
            >
              Use {row.recovery?.provider}
            </button>
          )}
          {row.actions.map(
            (action) =>
              labels[action] && (
                <button key={action} onClick={() => call(action)}>
                  {labels[action]}
                </button>
              ),
          )}
          {row.conversation_id && (
            <button onClick={conversation}>
              {row.actions.includes('review') ? 'Review' : 'Open conversation'}
            </button>
          )}
          {row.actions.includes('dismiss') && (
            <button className="dismiss" onClick={() => call('dismiss')}>
              Dismiss
            </button>
          )}
        </fieldset>
      </div>
    </article>
  )
}

function ScheduledBanner({ data, review, act }: { data?: Inbox; review: () => void; act: Act }) {
  const [selected, setRow] = useState<Notice>()
  const [paused, setPaused] = useState(false)
  // A read or reschedule on another device also releases a sticky banner.
  const candidates = selected?.source === 'reminder' ? data?.links : data?.items
  const row = candidates?.some(
    (item) => item.id === selected?.id && item.unread && item.version === selected.version,
  )
    ? selected
    : undefined
  const shown = useRef(new Set<string>())
  const navigate = useNavigate()
  const duration = data?.duration ?? 5
  useEffect(() => {
    const next = data?.alert
    if (
      !next ||
      row ||
      shown.current.has(next.id) ||
      document.hidden ||
      document.activeElement?.matches('input,textarea,[contenteditable=true]') ||
      document.querySelector('.assistant-work section')
    )
      return
    const timer = window.setTimeout(() => {
      setPaused(false)
      setRow(next)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [data, row])
  useEffect(() => {
    if (!row || shown.current.has(row.id)) return
    shown.current.add(row.id)
    void delivery('display', { id: row.id, version: row.version }).catch(() => shown.current.delete(row.id))
  }, [row])
  useEffect(() => {
    if (!row || paused || !duration) return
    const t = window.setTimeout(
      () => setRow(undefined),
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 10000 : duration * 1000,
    )
    return () => window.clearTimeout(t)
  }, [row, duration, paused])
  if (!row) return null
  const open = async () => {
    setRow(undefined)
    const fresh = await fetchJson<Inbox>('/assistant/notifications').catch(() => undefined)
    const latest = (row.source === 'reminder' ? fresh?.links : fresh?.items)?.find(
      (n) => n.id === row.id && n.version === row.version,
    )
    if (!latest) {
      review()
      return
    }
    void act('read', [latest])
    const path = latest.targets[0] && destination(latest.targets[0])
    if (path) void navigate(path)
    else review()
  }
  return (
    <aside className="assistant-work" aria-label="Reminder">
      <section
        onMouseEnter={() => setPaused(true)}
        onMouseLeave={() => setPaused(false)}
        onFocus={() => setPaused(true)}
        onBlur={() => setPaused(false)}
      >
        <div className="assistant-work-row">
          <strong>{row.title}</strong>
          <button aria-label="Dismiss reminder" onClick={() => setRow(undefined)}>
            ×
          </button>
        </div>
        <p role="status">{row.detail}</p>
        <button onClick={() => void open()}>{row.status === 'digest' ? 'Review' : 'View'}</button>
      </section>
    </aside>
  )
}
