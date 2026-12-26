import { NotificationBell } from '../features/assistant/NotificationCentre'
import { Fragment, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'
import { getActivityRepository } from '../features/activity/activityRepository'
import { plannerSync } from '../features/battle-plan/plannerSync'
import { CurrentActivityControl } from '../features/activity/CurrentActivityControl'
import { CommandBar } from '../features/activity/CommandBar'
import { api } from '../lib/api'
import { plannerKey } from '../lib/plannerSession'
import { calendarIsoDateInTimeZone } from '../lib/time'
import { ThemeToggle } from './ThemeToggle'
import { useWorkouts, workoutHref } from '../features/workouts/useWorkouts'
import { NavigationRail } from './NavigationRail'

const plannerZone = () => plannerSync?.current().data?.tasks.timezone
const noSubscription = () => () => {}

const destinations = [
  { label: 'Day', icon: 'calendar_today', to: '/' },
  { label: 'Chronicle', icon: 'history', to: '/history' },
  { label: 'Tasks', icon: 'view_kanban', to: '/battle-plan' },
  { label: 'Assistant', icon: 'auto_awesome', to: '/assistant' },
  { label: 'Trends', icon: 'monitoring', to: '/history?view=trends' },
  { label: 'Habits', icon: 'fact_check', to: '/habits' },
  { label: 'Workouts', icon: 'fitness_center', to: '/workouts' },
  { label: 'Recurring Tasks', icon: 'repeat', to: '/battle-plan?view=recurring' },
  { label: 'Time Goals', icon: 'track_changes', to: '/time-goals' },
  { label: 'Change History', icon: 'rate_review', to: '/change-history' },
  { label: 'Task Types', icon: 'category', to: '/task-types' },
]
type Destination = typeof destinations[number]
const defaultShortcuts = destinations.filter(item => ['/', '/history', '/battle-plan', '/assistant'].includes(item.to))
const shortcutKey = 'timebox.shortcuts.v1'
const railKey = 'timebox.rail.collapsed'
const iconButton = 'inline-grid size-11 shrink-0 place-items-center rounded-full hover:bg-surface-container-low dark:hover:bg-dark-surface-container-high disabled:opacity-30'

function readShortcuts() {
  try {
    const raw = localStorage.getItem(plannerKey(shortcutKey))
    const saved: unknown = raw && JSON.parse(raw)
    if (!Array.isArray(saved)) return defaultShortcuts
    const paths = saved.map(path => path === '/assistant?view=review' ? '/change-history' : path)
    return [...new Set(paths)].flatMap(path => destinations.filter(item => item.to === path))
  } catch { return defaultShortcuts }
}

function Icon({ name }: { name: string }) {
  return <span className="material-symbols-outlined text-[20px]" aria-hidden>{name}</span>
}

function ShortcutEditor({ shortcuts, pages, close, save }: { shortcuts: Destination[]; pages: Destination[]; close: () => void; save: (items: Destination[]) => void }) {
  const [opened] = useState(shortcuts)
  const [draft, setDraft] = useState(opened)
  const [error, setError] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  function move(index: number, offset: number) {
    const next = [...draft]
    next.splice(index + offset, 0, ...next.splice(index, 1))
    setDraft(next)
  }
  function commit() {
    // Keep shortcuts another tab added or removed since opening, and a Workouts shortcut hidden while it is off.
    const latest = readShortcuts()
    const items = draft.filter(item => latest.includes(item) || !opened.includes(item))
    latest.forEach((item, index) => {
      if (!opened.includes(item) && !items.includes(item)) items.splice(index, 0, item)
    })
    try { localStorage.setItem(plannerKey(shortcutKey), JSON.stringify(items.map(item => item.to))) }
    catch { setError(true); return }
    save(items)
    close()
  }
  return <dialog ref={dialog} aria-label="Edit shortcuts" onCancel={close}
    className="m-auto max-h-[90dvh] w-[min(28rem,94vw)] rounded-2xl bg-surface px-5 text-sm text-on-surface backdrop:bg-black/50 dark:bg-dark-surface-container dark:text-dark-on-surface">
    <h2 className="mt-5 text-xl font-medium">Edit shortcuts</h2>
    <p className="my-3">Show these pages first in the sidebar and in the bottom bar on smaller screens.</p>
    {draft.map((item, index) => <div key={item.to} className="flex items-center">
      <span className="mr-auto">{item.label}</span>
      <button className={iconButton} disabled={!index} aria-label={`Move ${item.label} up`} onClick={() => move(index, -1)}><Icon name="arrow_upward" /></button>
      <button className={iconButton} disabled={index === draft.length - 1} aria-label={`Move ${item.label} down`} onClick={() => move(index, 1)}><Icon name="arrow_downward" /></button>
      <button className={iconButton} aria-label={`Remove ${item.label}`} onClick={() => setDraft(draft.filter(row => row !== item))}><Icon name="remove" /></button>
    </div>)}
    <div className="mt-2 border-t border-outline-variant pt-2 dark:border-dark-outline-variant">
      {pages.filter(item => !draft.includes(item)).map(item => <button key={item.to} aria-label={`Add ${item.label}`} onClick={() => setDraft([...draft, item])}
        className="flex min-h-11 w-full items-center justify-between pr-3 hover:underline">{item.label}<Icon name="add" /></button>)}
    </div>
    <div className="sticky bottom-0 flex flex-wrap items-center justify-end gap-4 bg-surface py-3 dark:bg-dark-surface-container">
      {error && <p role="alert">Allow browser storage to save shortcuts.</p>}
      <button className="min-h-11" onClick={close}>Cancel</button>
      <button className="min-h-11 rounded-lg bg-accent px-4 text-on-accent dark:bg-accent-dark dark:text-on-accent-dark" onClick={commit}>Save shortcuts</button>
    </div>
  </dialog>
}

export function Layout({ children, mainClassName }: { children: ReactNode; mainClassName?: string }) {
  const { pathname, search } = useLocation()
  const { snapshot: workouts, active: activeWorkout } = useWorkouts()
  const pages = destinations.filter(item => item.to !== '/workouts' || workouts?.enabled)
  const zone = useSyncExternalStore(plannerSync?.subscribe ?? noSubscription, plannerZone)
  const [today, setToday] = useState<string | null>(null)
  const [shortcuts, setShortcuts] = useState(readShortcuts)
  const visibleShortcuts = shortcuts.filter(item => pages.includes(item))
  const [editing, setEditing] = useState(false)
  const [rail, setRail] = useState<HTMLDivElement | null>(null)
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem(plannerKey(railKey)) === 'true' } catch { return false }
  })
  const menu = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    try { localStorage.setItem(plannerKey(railKey), String(collapsed)) } catch { return }
  }, [collapsed])
  useEffect(() => {
    function toggleRail(event: KeyboardEvent) {
      if (event.key !== '[' || event.defaultPrevented || event.repeat || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return
      if (!window.matchMedia?.('(min-width: 1024px)').matches || menu.current?.closest('[inert]') || document.querySelector('dialog[open]')) return
      if (event.target instanceof HTMLElement && (event.target.isContentEditable || event.target.closest('input, textarea, select, [role="textbox"]'))) return
      event.preventDefault()
      setCollapsed(value => !value)
    }
    window.addEventListener('keydown', toggleRail)
    return () => window.removeEventListener('keydown', toggleRail)
  }, [])
  useEffect(() => {
    const repository = getActivityRepository()
    // Health only fills in until activity reports a zone. Its reply can predate a saved zone change.
    let settled = false
    const fallback = (value: string | null) => { if (!settled) setToday(value) }
    if (!zone) void api.health().then(health => fallback(health.today)).catch(() => fallback(null))
    const unsubscribe = repository.subscribe(() => {
      const snapshot = repository.getSnapshot().snapshot
      if (!snapshot) return
      settled = true
      setToday(calendarIsoDateInTimeZone(new Date(repository.now()), snapshot.reporting_timezone))
    })
    return () => { settled = true; unsubscribe() }
  }, [zone])
  // A remounted rail must link directly to the cached Day before health replies.
  const dayDate = zone ? calendarIsoDateInTimeZone(new Date(getActivityRepository().now()), zone) : today
  const subview = `${pathname}?view=${new URLSearchParams(search).get('view')}`
  const selected = pathname.startsWith('/day/') ? '/' : destinations.find(item => item.to === subview)?.to ?? pathname
  const href = (item: Destination) => item.to === '/' && dayDate ? `/day/${dayDate}` : item.to
  function link(item: Destination, mobile = false, compact = false) {
    const active = selected === item.to
    const shape = mobile ? 'grow flex-col justify-center gap-0.5 px-3 text-[10px] whitespace-nowrap' : compact ? 'justify-center' : 'gap-3 px-3 text-sm lg:min-h-9'
    return <Link key={item.to} to={href(item)} title={compact ? item.label : undefined}
      aria-label={mobile ? `${item.label} mobile navigation` : item.label} aria-current={active ? 'page' : undefined}
      onClick={() => menu.current?.close()}
      className={`flex min-h-11 items-center rounded-lg font-headline ${shape} ${active ? 'bg-accent/10 font-semibold text-accent dark:text-accent-dark' : 'text-on-surface-variant hover:bg-surface-container-low dark:hover:bg-dark-surface-container-high'}`}>
      <Icon name={item.icon} />{!compact && item.label}
    </Link>
  }
  function directory(desktop: boolean) {
    const compact = desktop && collapsed
    const nested = desktop && !compact && (pathname === '/battle-plan' || pathname === '/task-types')
    const directoryPages = [...visibleShortcuts, ...pages.filter(item => !visibleShortcuts.includes(item))]
    return <nav aria-label="Pages" className="flex flex-col gap-0.5">
      {directoryPages.map((item, index) => <Fragment key={item.to}>
        {index > 0 && index === visibleShortcuts.length && <hr className="my-2 border-outline-variant/50" />}
        {!(nested && (item.to === '/task-types' || item.to === '/battle-plan?view=recurring')) && link(item, false, compact)}
        {desktop && item.to === '/battle-plan' && <div ref={setRail} hidden={compact} className="ml-5 border-l border-outline-variant/50 pl-1 empty:hidden" />}
      </Fragment>)}
      <button aria-label="Edit shortcuts" title="Edit shortcuts" className={`mt-2 flex min-h-11 items-center gap-3 text-sm text-on-surface-variant hover:underline ${compact ? 'justify-center' : 'px-3'}`} onClick={() => { menu.current?.close(); setShortcuts(readShortcuts()); setEditing(true) }}><Icon name="tune" />{!compact && 'Edit shortcuts'}</button>
    </nav>
  }
  const toggleLabel = collapsed ? 'Expand navigation' : 'Collapse navigation'
  return <div className="min-h-screen bg-surface font-body text-on-surface selection:bg-primary-container selection:text-on-primary-container dark:bg-dark-background dark:text-dark-on-surface">
    <aside className={`fixed inset-y-0 left-0 z-60 hidden overflow-y-auto border-r border-outline-variant/40 bg-surface pb-4 lg:block ${collapsed ? 'w-14 px-1' : 'w-[232px] px-2'}`}>
      <div className={`sticky top-0 z-20 mb-2 flex h-(--app-header-height) items-center bg-surface ${collapsed ? 'justify-center' : 'justify-between pl-3'}`}>
        {!collapsed && <span className="font-headline text-lg font-bold tracking-tight">Timebox</span>}
        <button className={iconButton} aria-label={toggleLabel} aria-expanded={!collapsed} aria-keyshortcuts="[" title={`${toggleLabel} ([)`} onClick={() => setCollapsed(!collapsed)}><Icon name={collapsed ? 'left_panel_open' : 'left_panel_close'} /></button>
      </div>
      {directory(true)}
    </aside>
    <dialog ref={menu} aria-label="Navigation" className="m-auto max-h-[90dvh] w-80 rounded-2xl bg-surface p-4 text-on-surface backdrop:bg-black/50 dark:bg-dark-background dark:text-dark-on-surface">
      <div className="flex items-center justify-between pl-3">Timebox<button aria-label="Close navigation" className={iconButton} onClick={() => menu.current?.close()}><Icon name="close" /></button></div>
      {directory(false)}
    </dialog>
    {editing && <ShortcutEditor shortcuts={visibleShortcuts} pages={pages} save={items => setShortcuts(items)} close={() => setEditing(false)} />}
    <div className={`min-h-screen pb-20 lg:pb-0 ${collapsed ? 'lg:ml-14' : 'lg:ml-[232px]'}`}>
      <header data-app-header className="sticky top-0 z-50 flex h-(--app-header-height) w-full items-center border-b border-outline-variant/40 bg-surface px-1 sm:gap-2 sm:px-4 lg:px-6">
        <button aria-label="Open navigation" className={`${iconButton} lg:hidden`} onClick={() => menu.current?.showModal()}><Icon name="menu" /></button>
        <CommandBar pages={[...pages.map(item => ({ ...item, to: href(item) })), { label: 'Settings', icon: 'settings', to: '/settings' }]} />
        <CurrentActivityControl />
        {activeWorkout && pathname !== '/workouts' && <Link className="inline-flex min-h-10 shrink-0 items-center gap-1 rounded-full bg-done-tint px-2 text-done dark:bg-done-dark-tint dark:text-done-dark"
          to={workoutHref(activeWorkout.id)} aria-label={'Resume workout ' + activeWorkout.name} title={'Resume workout ' + activeWorkout.name}>
          <Icon name="fitness_center" /><span className="hidden text-xs font-medium xl:inline">Resume workout</span>
        </Link>}
        <div className="flex shrink-0 items-center">
          <button className={`${iconButton} max-[359px]:hidden`} aria-label="Ask Assistant" title="Ask Assistant (Ctrl/⌘ Shift K)" onClick={() => window.dispatchEvent(new Event('timebox:assistant-open'))}><Icon name="auto_awesome" /></button>
          <NotificationBell />
          <NavLink to="/settings" aria-label="Settings" title="Settings" className={iconButton}><Icon name="settings" /></NavLink>
          <ThemeToggle />
        </div>
      </header>
      <main className={mainClassName ?? 'w-full max-w-7xl px-4 py-6 sm:px-6'}><NavigationRail.Provider value={rail}>{children}</NavigationRail.Provider></main>
    </div>
    {visibleShortcuts.length > 0 && <nav aria-label="Shortcuts" className="fixed inset-x-0 bottom-0 z-70 flex overflow-x-auto border-t border-outline-variant/20 bg-surface/95 p-2 backdrop-blur-xl dark:border-dark-outline-variant dark:bg-dark-background/95 lg:hidden">
      {visibleShortcuts.map(item => link(item, true))}
    </nav>}
  </div>
}
