import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'
import { getActivityRepository } from '../features/activity/activityRepository'
import { CurrentActivityControl } from '../features/activity/CurrentActivityControl'
import { QuickTrackingControl } from '../features/activity/QuickTrackingControl'
import { api } from '../lib/api'
import { multiUser, plannerKey } from '../lib/plannerSession'
import { calendarIsoDateInTimeZone } from '../lib/time'
import { ThemeToggle } from './ThemeToggle'

const destinations = [
  { label: 'Day', icon: 'calendar_today', to: '/' },
  { label: 'Chronicle', icon: 'history', to: '/history' },
  { label: 'Battle Plan', icon: 'view_kanban', to: '/battle-plan' },
  ...multiUser ? [] : [{ label: 'Assistant', icon: 'auto_awesome', to: '/assistant' }],
  { label: 'Trends', icon: 'monitoring', to: '/history?view=trends' },
  { label: 'Habits', icon: 'fact_check', to: '/habits' },
  { label: 'Recurring Tasks', icon: 'repeat', to: '/battle-plan?view=recurring' },
  { label: 'Time Goals', icon: 'track_changes', to: '/time-goals' },
  { label: 'Change History', icon: 'rate_review', to: '/change-history' },
  { label: 'Task Types', icon: 'category', to: '/task-types' },
]
type Destination = typeof destinations[number]
const defaultShortcuts = destinations.filter(item => ['/', '/history', '/battle-plan', '/assistant'].includes(item.to))
const shortcutKey = 'timebox.shortcuts.v1'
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

function ShortcutEditor({ shortcuts, close, save }: { shortcuts: Destination[]; close: () => void; save: (items: Destination[]) => void }) {
  const [draft, setDraft] = useState(shortcuts)
  const [error, setError] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  function move(index: number, offset: number) {
    const next = [...draft]
    next.splice(index + offset, 0, ...next.splice(index, 1))
    setDraft(next)
  }
  function commit() {
    try { localStorage.setItem(plannerKey(shortcutKey), JSON.stringify(draft.map(item => item.to))) }
    catch { setError(true); return }
    save(draft)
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
      {destinations.filter(item => !draft.includes(item)).map(item => <button key={item.to} aria-label={`Add ${item.label}`} onClick={() => setDraft([...draft, item])}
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
  const [today, setToday] = useState<string | null>(null)
  const [shortcuts, setShortcuts] = useState(readShortcuts)
  const [editing, setEditing] = useState(false)
  const menu = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const repository = getActivityRepository()
    void api.health().then(health => setToday(health.today)).catch(() => setToday(null))
    return repository.subscribe(() => {
      const snapshot = repository.getSnapshot().snapshot
      if (snapshot) setToday(calendarIsoDateInTimeZone(new Date(repository.now()), snapshot.reporting_timezone))
    })
  }, [])
  const subview = `${pathname}?view=${new URLSearchParams(search).get('view')}`
  const selected = pathname.startsWith('/day/') ? '/' : destinations.find(item => item.to === subview)?.to ?? pathname
  function link(item: Destination, mobile = false) {
    const active = selected === item.to
    return <Link key={item.to} to={item.to === '/' && today ? `/day/${today}` : item.to}
      aria-label={mobile ? `${item.label} mobile navigation` : item.label} aria-current={active ? 'page' : undefined}
      onClick={() => menu.current?.close()}
      className={`flex min-h-11 items-center rounded-xl font-headline ${mobile ? 'grow flex-col justify-center gap-0.5 px-3 text-[10px] whitespace-nowrap' : 'gap-3 px-3 tracking-tight'} ${active ? 'bg-surface-container-low font-medium dark:bg-dark-surface-container-high' : 'text-on-surface-variant hover:bg-surface-container-low dark:text-dark-on-surface-variant dark:hover:bg-dark-surface-container-high'}`}>
      <Icon name={item.icon} />{item.label}
    </Link>
  }
  const directory = <nav aria-label="Pages" className="flex flex-col gap-1">
    {shortcuts.map(item => link(item))}
    {shortcuts.length > 0 && <hr className="my-2 border-outline-variant/50 dark:border-dark-outline-variant" />}
    {destinations.filter(item => !shortcuts.includes(item)).map(item => link(item))}
    <button className="mt-3 flex min-h-11 items-center gap-3 px-3 text-sm hover:underline" onClick={() => { menu.current?.close(); setEditing(true) }}><Icon name="tune" />Edit shortcuts</button>
  </nav>
  return <div className="min-h-screen bg-surface font-body text-on-surface selection:bg-primary-container selection:text-on-primary-container dark:bg-dark-background dark:text-dark-on-surface">
    <aside className="fixed top-0 left-0 z-60 hidden h-screen w-64 overflow-y-auto bg-surface px-6 py-8 dark:bg-dark-background lg:block">
      <h1 className="mb-8 px-3 font-headline text-lg font-medium tracking-widest uppercase">Timebox</h1>
      {directory}
    </aside>
    <dialog ref={menu} aria-label="Navigation" className="m-auto max-h-[90dvh] w-80 rounded-2xl bg-surface p-4 text-on-surface backdrop:bg-black/50 dark:bg-dark-background dark:text-dark-on-surface">
      <div className="flex items-center justify-between pl-3">Timebox<button aria-label="Close navigation" className={iconButton} onClick={() => menu.current?.close()}><Icon name="close" /></button></div>
      {directory}
    </dialog>
    {editing && <ShortcutEditor shortcuts={shortcuts} save={setShortcuts} close={() => setEditing(false)} />}
    <div className="min-h-screen pb-20 lg:ml-64 lg:pb-0">
      <header data-app-header className="sticky top-0 z-50 flex h-20 w-full items-center bg-surface px-2 dark:bg-dark-background sm:gap-2 sm:px-8 lg:h-24 lg:px-12">
        <button aria-label="Open navigation" className={`${iconButton} lg:hidden`} onClick={() => menu.current?.showModal()}><Icon name="menu" /></button>
        <span className="mr-auto hidden font-headline text-xl font-light tracking-tighter sm:inline lg:hidden">Timebox</span>
        <CurrentActivityControl />
        <div className="ml-auto flex shrink-0 items-center sm:gap-2">
          {!multiUser && <QuickTrackingControl />}
          {!multiUser && <button className={iconButton} aria-label="Ask Assistant" title="Ask Assistant (Ctrl/⌘ K)" onClick={() => window.dispatchEvent(new Event('timebox:assistant-open'))}><Icon name="auto_awesome" /></button>}
          <NavLink to="/settings" aria-label="Settings" className="flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-full text-sm hover:bg-surface-container-low sm:px-3 dark:hover:bg-dark-surface-container"><Icon name="settings" /><span className="hidden sm:inline">Settings</span></NavLink>
          <ThemeToggle />
        </div>
      </header>
      <main className={mainClassName ?? 'w-full max-w-7xl px-4 py-12 sm:px-8 lg:px-12'}>{children}</main>
    </div>
    {shortcuts.length > 0 && <nav aria-label="Shortcuts" className="fixed inset-x-0 bottom-0 z-70 flex overflow-x-auto border-t border-outline-variant/20 bg-surface/95 p-2 backdrop-blur-xl dark:border-dark-outline-variant dark:bg-dark-background/95 lg:hidden">
      {shortcuts.map(item => link(item, true))}
    </nav>}
  </div>
}
