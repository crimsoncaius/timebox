import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { TemplateForm } from '../battle-plan/RecurringPage'
import { Layout } from '../../components/Layout'
import { useModalFocus } from '../../components/useModalFocus'
import { api, type RecurringTemplate } from '../../lib/api'
import { errorMessage } from '../../lib/errors'
import { plannerKey } from '../../lib/plannerSession'
import { addDaysIso } from '../../lib/time'
import { habitsApi, type Habit, type HabitDay, type HabitsWeek, type HabitTarget, type HabitTotal } from './habitsApi'

const recurringPath = '/battle-plan?view=recurring'
const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const weekDate = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })
const fullDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'full', timeZone: 'UTC' })
const monthName = new Intl.DateTimeFormat(undefined, { month: 'short', timeZone: 'UTC' })
const control = 'inline-flex min-h-11 items-center justify-center rounded-xl px-3 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:opacity-40 aria-disabled:opacity-40'
const neutralControl = `${control} bg-surface-container-low hover:bg-surface-container dark:bg-dark-surface-container-low dark:hover:bg-dark-surface-container`
const primaryControl = `${control} gap-1.5 bg-accent text-on-accent hover:brightness-95 dark:bg-accent-dark dark:text-on-accent-dark`
const muted = 'text-on-surface-variant dark:text-dark-on-surface-variant'
const collapsedGroupsKey = 'timebox:habits:collapsed-groups'

function calendarDate(value: string) {
  return new Date(`${value}T12:00:00Z`)
}

function weekOf(date: string) {
  return addDaysIso(date, -((calendarDate(date).getUTCDay() + 6) % 7))
}

function cadence(habit: Habit) {
  const period = { daily: 'day', weekly: 'week', monthly: 'month' }[habit.frequency]
  if (habit.mode === 'quota') return `${habit.quota_count}× per ${period}`
  const repeat = habit.interval === 1 ? '' : `Every ${habit.interval} ${period}s`
  if (habit.frequency === 'daily') return repeat || 'Daily'
  if (habit.frequency === 'weekly') return [habit.weekdays.map((index) => weekdays[index]).join(', '), repeat].filter(Boolean).join(' · ')
  return `Day ${habit.month_day} · ${repeat || 'Monthly'}`
}

type QuotaDay = { templateId: number; date: string }
type LoadError = { date?: string; message: string }

function checklistProgress(habit: Habit, date: string) {
  let done = 0
  let due = 0
  for (const item of habit.items) {
    const day = item.days.find(day => day.date === date)
    if (!day || day.state === 'not_due' || day.state === 'excused') continue
    due++
    if (day.state === 'met') done++
  }
  return { done, due }
}

function readCollapsedGroups() {
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(plannerKey(collapsedGroupsKey)) ?? '[]')
    return new Set(Array.isArray(ids) ? ids.filter((id): id is number => typeof id === 'number') : [])
  } catch {
    return new Set<number>()
  }
}

export function HabitsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const weekParam = searchParams.get('week')
  const habitParam = searchParams.get('habit')
  const focus = habitParam && /^\d+(:\d+)?$/.test(habitParam) ? habitParam : undefined
  const requestedWeek = weekParam && /^\d{4}-\d{2}-\d{2}$/.test(weekParam) ? weekParam : undefined
  const [week, setWeek] = useState<HabitsWeek | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<LoadError | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [quotaDay, setQuotaDay] = useState<QuotaDay | null>(null)
  const [adding, setAdding] = useState(false)
  const [editor, setEditor] = useState<RecurringTemplate | null | undefined>(undefined)

  async function editHabit(id: number) {
    setSaving(true)
    setSaveError(null)
    try {
      setEditor(await api.getRecurringTemplate(id))
    } catch (cause) {
      setSaveError(errorMessage(cause, 'Could not load this habit.'))
    } finally {
      setSaving(false)
    }
  }
  const [collapsed, setCollapsed] = useState(readCollapsedGroups)
  useEffect(() => {
    if (!week || !requestedWeek || !focus || loading) return
    const cell = document.querySelector<HTMLElement>('[data-habit-id="' + focus + '"] [data-date="' + requestedWeek + '"]')
    if (!cell) return
    cell.scrollIntoView?.({ block: 'center' })
    cell.classList.add('ring-2', 'ring-accent', 'rounded-lg')
    return () => cell.classList.remove('ring-2', 'ring-accent', 'rounded-lg')
  }, [week, requestedWeek, focus, loading])

  const latestLoad = useRef(0)
  const savingRef = useRef(false)

  const load = useCallback(async (date?: string) => {
    const request = ++latestLoad.current
    setLoading(true)
    setLoadError(null)
    setSaveError(null)
    try {
      const result = await habitsApi.week(date)
      if (request === latestLoad.current) setWeek(result)
    } catch (cause) {
      if (request === latestLoad.current) {
        setLoadError({ date, message: errorMessage(cause, 'Could not load Habits.') })
      }
    } finally {
      if (request === latestLoad.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load(requestedWeek)
    return () => { latestLoad.current += 1 }
  }, [load, requestedWeek])

  useEffect(() => {
    try {
      localStorage.setItem(plannerKey(collapsedGroupsKey), JSON.stringify([...collapsed]))
    } catch {
      return
    }
  }, [collapsed])

  function showWeek(date?: string) {
    if (date === requestedWeek) void load(date)
    else setSearchParams(date ? { week: date } : {})
  }

  async function record(target: HabitTarget, done: boolean) {
    if (loading || savingRef.current) return
    const request = latestLoad.current
    savingRef.current = true
    setSaving(true)
    setSaveError(null)
    try {
      const updated = await habitsApi.record(target, done)
      if (request === latestLoad.current) setWeek(updated)
    } catch (cause) {
      if (request === latestLoad.current) setSaveError(errorMessage(cause, 'Could not update this habit. Try again.'))
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }

  const currentWeek = week ? weekOf(week.today) : null
  const viewedWeek = week?.week_start
  const busy = loading || saving
  const quota = quotaDay && week?.habits.find((habit) => habit.template_id === quotaDay.templateId)
  const sessionDay = quota && quota.days.find((day) => day.date === quotaDay?.date)
  const dates = week ? weekdays.map((_, index) => addDaysIso(week.week_start, index)) : []
  const rows = week?.habits.map(habit => ({ habit, checklist: dates.map(date => checklistProgress(habit, date)) })) ?? []

  return (
    <Layout mainClassName="w-full max-w-7xl px-4 py-6 sm:px-8 lg:px-10">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="font-headline text-2xl font-medium tracking-tight">Habits</h1>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={control} disabled={busy} onClick={() => setAdding(true)}>Track an existing task or checklist item</button>
          <button type="button" className={primaryControl} disabled={busy || !week} onClick={() => setEditor(null)}><Icon name="add" />Add habit</button>
        </div>
      </header>

      <section className="mt-3" aria-label="Habit week" aria-busy={busy}>
        {loadError && (
          <div className="mb-4 flex flex-wrap items-center gap-x-3 text-sm text-error dark:text-error-container" role="alert">
            <span>{loadError.message}</span>
            <button type="button" className={neutralControl} disabled={busy} onClick={() => void load(loadError.date)}>Retry</button>
          </div>
        )}
        {saveError && !quotaDay && <p role="alert" className="mb-4 text-sm text-error dark:text-error-container">{saveError}</p>}
        {loading && !week && <p role="status" className={muted}>Loading habits…</p>}

        {week && (
          <>
            <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2 sm:justify-between">
              <h2 className={`text-sm font-medium tabular-nums ${muted}`} aria-live="polite">
                {weekDate.formatRange(calendarDate(week.week_start), calendarDate(addDaysIso(week.week_start, 6)))}
              </h2>
              <div className="flex gap-1.5">
                <button type="button" aria-label="Previous week" className={neutralControl} disabled={busy || week.week_start <= week.earliest_week_start} onClick={() => showWeek(addDaysIso(week.week_start, -7))}>
                  <Icon name="chevron_left" />
                </button>
                <button type="button" className={neutralControl} disabled={busy || week.week_start === currentWeek} onClick={() => showWeek()}>This week</button>
                <button type="button" aria-label="Next week" className={neutralControl} disabled={busy || week.week_start === currentWeek} onClick={() => {
                  const next = addDaysIso(week.week_start, 7)
                  showWeek(next === currentWeek ? undefined : next)
                }}>
                  <Icon name="chevron_right" />
                </button>
              </div>
            </div>
            {week.habits.length ? (
              <div className="max-w-5xl rounded-xl border border-outline-variant/30 bg-surface-container-lowest">
                <table aria-label="Weekly habits" className="w-full table-fixed border-collapse text-sm">
                  <colgroup>
                    <col className="w-[27%]" />
                    <col span={7} className="w-[8.5%]" />
                    <col className="w-[13.5%]" />
                  </colgroup>
                  <thead className={muted}>
                    <tr>
                      <th scope="col" className="py-3 pl-2 text-left text-xs font-medium sm:pl-4">Habit</th>
                      {dates.map((date, index) => (
                          <th key={date} scope="col" className="py-2 text-center text-xs font-medium">
                            <time dateTime={date} aria-current={date === week.today ? 'date' : undefined} className={date === week.today ? 'text-accent dark:text-accent-dark' : undefined}>
                              <span className="block">{weekdays[index]}</span>
                              <span className="block font-semibold tabular-nums">{Number(date.slice(8))}</span>
                            </time>
                          </th>
                      ))}
                      <th scope="col" className="py-3 text-center text-xs font-medium">Total</th>
                    </tr>
                  </thead>
                  {rows.map(({ habit, checklist }) => (
                    <HabitRows key={habit.template_id} habit={habit} onEdit={() => void editHabit(habit.template_id)} checklist={checklist} dates={dates} today={week.today} busy={busy} expanded={!collapsed.has(habit.template_id) || !!focus?.startsWith(habit.template_id + ':')}
                      onToggle={() => setCollapsed((previous) => {
                        const next = new Set(previous)
                        if (next.has(habit.template_id)) next.delete(habit.template_id)
                        else next.add(habit.template_id)
                        return next
                      })}
                      onRecord={record}
                      onQuota={(day) => { setSaveError(null); setQuotaDay(day) }}
                    />
                  ))}
                  <tfoot className={`${rowRule} bg-surface-container-low/50 text-xs ${muted}`}>
                    <tr>
                      <th scope="row" className="py-2.5 pl-2 text-left font-medium sm:pl-4">Done per day</th>
                      {dates.map((date, index) => (
                        <td key={date} className="text-center tabular-nums">
                          {date > week.today ? '–' : rows.filter(({ habit, checklist }) => {
                            if (habit.tracked) {
                              const state = habit.days.find(day => day.date === date)?.state
                              return state === 'met' || state === 'count'
                            }
                            const { done, due } = checklist[index]
                            return due > 0 && done === due
                          }).length}
                        </td>
                      ))}
                      <td />
                    </tr>
                  </tfoot>
                </table>
              </div>
            ) : (
              <div className={`rounded-xl bg-surface-container-lowest p-6 dark:bg-dark-surface-container-low ${muted}`}>
                <p>{viewedWeek === currentWeek ? 'No habits this week. Add a habit to start tracking your progress.' : 'No habits were active this week.'}</p>
              </div>
            )}
          </>
        )}
      </section>

      {quotaDay && quota && sessionDay && (
        <HabitDialog title={quota.title} onClose={() => { if (!savingRef.current) { setQuotaDay(null); setSaveError(null) } }}>
          <p className={`mt-1 text-sm ${muted}`}>{fullDate.format(calendarDate(quotaDay.date))}</p>
          {saveError && <p role="alert" className="mt-4 text-sm text-error dark:text-error-container">{saveError}</p>}
          <div className="mt-5 flex items-center justify-between gap-3 rounded-xl bg-surface-container-low p-3 dark:bg-dark-surface-container-low">
            <button type="button" aria-label="Remove one session" className={neutralControl}
              aria-disabled={busy || !sessionDay.tickable || sessionDay.count === 0}
              onClick={() => { if (sessionDay.tickable && sessionDay.count > 0) void record(quotaDay, false) }}>
              <Icon name="remove" />
            </button>
            <div className="text-center" aria-live="polite">
              <div className="font-headline text-2xl tabular-nums">{sessionDay.count}{sessionDay.target ? ` / ${sessionDay.target}` : ''}</div>
              <div className={`text-xs ${muted}`}>Sessions</div>
            </div>
            <button type="button" aria-label="Add one session" className={neutralControl}
              aria-disabled={busy || !sessionDay.tickable}
              onClick={() => { if (sessionDay.tickable) void record(quotaDay, true) }}>
              <Icon name="add" />
            </button>
          </div>
        </HabitDialog>
      )}

      {editor !== undefined && week && (
        <TemplateForm habit template={editor} initialMode={editor?.mode ?? 'scheduled'} applicationToday={week.today}
          onClose={() => setEditor(undefined)}
          onSaved={async () => {
            setEditor(undefined)
            showWeek(editor ? requestedWeek : undefined)
          }}
        />
      )}
      {adding && (
        <AddHabitDialog onClose={() => setAdding(false)} onSaved={() => {
          setAdding(false)
          void load(requestedWeek)
        }} />
      )}
    </Layout>
  )
}

const rowRule = 'border-t border-outline-variant/25 dark:border-dark-outline-variant/50'

function HabitRows({ habit, onEdit, checklist, dates, today, busy, expanded, onToggle, onRecord, onQuota }: {
  habit: Habit
  onEdit: () => void
  checklist: ReturnType<typeof checklistProgress>[]
  dates: string[]
  today: string
  busy: boolean
  expanded: boolean
  onToggle: () => void
  onRecord: (target: HabitTarget, done: boolean) => Promise<void>
  onQuota: (target: QuotaDay) => void
}) {
  const renderCells = (days: HabitDay[], title: string, itemId?: number) => dates.map((date, index) => {
    const day = days.find(day => day.date === date)
    const parent = itemId === undefined
    const recordedDay = day && (!parent || habit.tracked) ? day : undefined
    const target = { templateId: habit.template_id, date, itemId }
    const quota = habit.mode === 'quota' && parent
    const progress = parent ? checklist[index] : null
    const groupState = progress?.due ? 'upcoming' : day?.state === 'not_due' ? 'not_due' : 'excused'
    return (
      <td key={date} data-date={date} className="py-1 text-center">
        {recordedDay && <DayCell day={recordedDay} title={title} busy={busy} quota={quota}
          onClick={() => quota ? onQuota(target) : void onRecord(target, recordedDay.state !== 'met')} />}
        {progress && progress.due > 0 && date <= today ? (
          <ChecklistCell {...progress} compact={!!recordedDay} today={date === today} />
        ) : !recordedDay && day && <DayCell day={{ ...day, state: groupState, tickable: false }} title={title} busy={busy} quota={false} />}
      </td>
    )
  })

  return (
    <tbody>
      <tr className={rowRule} data-habit-id={habit.tracked ? habit.template_id : undefined}>
        <th scope="row" className="py-2.5 pr-1 pl-2 text-left font-normal sm:pl-4">
          <Link data-habit-label to={`${recurringPath}&recurring=${habit.template_id}&status=${habit.status}`} className="block wrap-anywhere font-semibold hover:underline focus-visible:outline-2 focus-visible:outline-accent">{habit.title}</Link>
          <div className={`mt-0.5 flex flex-wrap items-center gap-x-2 text-xs ${muted}`}>
            <span>{cadence(habit)}</span>
            {habit.tracked && habit.status !== 'ended' && (
              <button type="button" disabled={busy} aria-label={`Edit ${habit.title}`} onClick={onEdit} className="min-h-7 hover:underline">Edit</button>
            )}
            {habit.items.length > 0 && (
              <button type="button" className="inline-flex min-h-6 items-center gap-0.5 rounded hover:underline focus-visible:outline-2 focus-visible:outline-accent" aria-expanded={expanded} onClick={onToggle}>
                <Icon name={expanded ? 'expand_less' : 'expand_more'} />
                <span>{habit.items.length} {habit.items.length === 1 ? 'item' : 'items'}</span>
              </button>
            )}
          </div>
        </th>
        {renderCells(habit.days, habit.title)}
        {habit.tracked ? <TotalCell total={habit.total} /> : <td />}
      </tr>
      {expanded && habit.items.map((item) => (
        <tr key={item.item_id} data-habit-id={`${habit.template_id}:${item.item_id}`} className="bg-surface-container-low/50 dark:bg-dark-surface-container/40">
          <th data-habit-label scope="row" className={`py-2.5 pr-1 pl-4 text-left text-xs font-medium wrap-anywhere sm:pl-8 ${muted}`}>{item.title}</th>
          {renderCells(item.days, `${habit.title} / ${item.title}`, item.item_id)}
          <TotalCell total={item.total} />
        </tr>
      ))}
    </tbody>
  )
}

function ChecklistCell({ done, due, compact, today }: { done: number; due: number; compact: boolean; today: boolean }) {
  const color = done === due ? cells.met.color : done > 0 ? cells.partial.color : cells.missed.color
  const description = `${done} of ${due} checklist items done`
  return (
    <span className={`mx-auto flex w-[calc(100%-3px)] max-w-11 items-center justify-center rounded-md text-[11px] font-semibold tabular-nums ${compact ? 'mt-0.5 min-h-5' : 'min-h-9'} ${color} ${today ? 'ring-1 ring-inset ring-accent dark:ring-accent-dark' : ''}`} title={description}>
      <span aria-hidden="true">{done}/{due}</span>
      <span className="sr-only">{description}</span>
    </span>
  )
}

const cells: Record<HabitDay['state'], { label: string; symbol: string; color: string }> = {
  not_due: { label: 'Not due', symbol: '', color: muted },
  excused: { label: 'Excused', symbol: 'remove', color: muted },
  upcoming: { label: 'Upcoming', symbol: '', color: 'ring-1 ring-inset ring-outline-variant/55' },
  open: { label: 'Open', symbol: '', color: 'text-accent ring-1 ring-inset ring-accent dark:text-accent-dark dark:ring-accent-dark' },
  met: { label: 'Met', symbol: 'check', color: 'bg-done text-on-done dark:bg-done-dark dark:text-on-done-dark' },
  missed: { label: 'Missed', symbol: '', color: `bg-surface-container-low dark:bg-dark-surface-container ${muted}` },
  partial: { label: 'Partially met', symbol: '', color: 'bg-done-tint text-done dark:bg-done-dark-tint dark:text-done-dark' },
  count: { label: 'Recorded', symbol: '', color: 'bg-done text-on-done dark:bg-done-dark dark:text-on-done-dark' },
  empty: { label: 'No sessions', symbol: '', color: `bg-surface-container-low dark:bg-dark-surface-container ${muted}` },
}

function DayCell({ day, title, busy, quota, onClick }: {
  day: HabitDay
  title: string
  busy: boolean
  quota: boolean
  onClick?: () => void
}) {
  const { label, symbol, color } = cells[day.state]
  const showCount = quota && ['met', 'missed', 'partial', 'count', 'open', 'empty'].includes(day.state)
  const count = day.target == null ? `${day.count}` : `${day.count}/${day.target}`
  const description = `${label}${showCount ? `, ${day.count}${day.target == null ? '' : ` of ${day.target}`} sessions` : ''}`
  const name = `${title}, ${fullDate.format(calendarDate(day.date))}: ${description}`
  const classes = `inline-flex min-h-9 w-[calc(100%-3px)] max-w-11 items-center justify-center rounded-md text-[11px] font-semibold tabular-nums sm:min-h-10 sm:text-xs ${color}`
  const content = showCount ? count : day.state === 'not_due' ? <span className="inline-block size-1 rounded-full bg-current" /> : symbol && <Icon name={symbol} />
  if (!day.tickable) {
    return <span className={classes} title={description}><span aria-hidden>{content}</span><span className="sr-only">{description}</span></span>
  }
  return (
    <button type="button" aria-label={name} aria-haspopup={quota ? 'dialog' : undefined} aria-pressed={quota ? undefined : day.state === 'met'}
      aria-disabled={busy} title={description} onClick={() => { if (!busy) onClick?.() }}
      className={`${classes} cursor-pointer hover:brightness-90 aria-disabled:cursor-wait focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-accent`}>
      <span aria-hidden>{content}</span>
    </button>
  )
}

function TotalCell({ total }: { total: HabitTotal }) {
  const unit = total.unit === 'month' && total.month ? `in ${monthName.format(calendarDate(total.month))}` : total.unit
  return (
    <td className={`py-1 text-center ${total.tone === 'met' ? 'text-done dark:text-done-dark' : muted}`}>
      <span className="block text-xs font-semibold tabular-nums sm:text-sm">{total.done}/{total.target}</span>
      <span className="block text-[10px] sm:text-xs">{unit}</span>
    </td>
  )
}

function Icon({ name }: { name: string }) {
  return <span aria-hidden className="material-symbols-outlined text-[17px]">{name}</span>
}

function HabitDialog({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  const dialog = useRef<HTMLElement>(null)
  useModalFocus(dialog, onClose)
  return (
    <div className="fixed inset-0 z-100 grid place-items-center bg-black/30 p-3" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
      <section ref={dialog} role="dialog" aria-modal="true" aria-label={title} className="max-h-[85dvh] w-full max-w-md overflow-y-auto rounded-2xl bg-surface-container-lowest p-5 shadow-xl dark:bg-dark-surface-container-low">
        <div className="flex items-center justify-between gap-4">
          <h2 className="font-headline text-2xl font-light">{title}</h2>
          <button type="button" aria-label="Close" className={neutralControl} onClick={onClose}><Icon name="close" /></button>
        </div>
        {children}
      </section>
    </div>
  )
}

function AddHabitDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [templates, setTemplates] = useState<RecurringTemplate[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [retry, setRetry] = useState(0)
  const [saving, setSaving] = useState(false)
  const savingRef = useRef(false)

  useEffect(() => {
    let active = true
    void api.listRecurringTemplates().then((data) => {
      if (active) setTemplates(data)
    }).catch((cause) => {
      if (active) setError(errorMessage(cause, 'Could not load recurring tasks.'))
    })
    return () => { active = false }
  }, [retry])

  async function add(template: RecurringTemplate, itemId?: number) {
    if (savingRef.current) return
    savingRef.current = true
    setSaving(true)
    setError(null)
    try {
      await api.patchRecurringTemplate(template.id, itemId === undefined
        ? { track_as_habit: true }
        : { habit_checklist_item_ids: [...template.checklist_items.filter((item) => item.track_as_habit).map((item) => item.id), itemId] })
      onSaved()
    } catch (cause) {
      setError(errorMessage(cause, 'Could not add this habit. Try again.'))
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }

  const candidates = templates?.filter((template) => !template.track_as_habit || template.checklist_items.some((item) => !item.track_as_habit))

  return (
    <HabitDialog title="Add habit" onClose={() => { if (!savingRef.current) onClose() }}>
      <p className={`mt-1 text-sm ${muted}`}>Choose a recurring task or checklist item. Past completions and checks count.</p>
      {error && <div role="alert" className="mt-4 text-sm text-error dark:text-error-container">
        {error}
        {!templates && <button type="button" className={`${neutralControl} ml-2`} onClick={() => { setError(null); setRetry((value) => value + 1) }}>Retry</button>}
      </div>}
      {!templates && !error && <p role="status" className={`mt-4 text-sm ${muted}`}>Loading recurring tasks…</p>}
      {candidates && (
        candidates.length ? (
          <ul className="mt-4 space-y-3" aria-busy={saving}>
            {candidates.map((template) => (
              <li key={template.id} className="border-t border-outline-variant/25 pt-2 dark:border-dark-outline-variant/50">
                {template.track_as_habit
                  ? <p className="px-3 py-2 text-sm font-medium">{template.title}</p>
                  : <button type="button" disabled={saving} className={`${neutralControl} w-full justify-between gap-3 text-left`} aria-label={`Track ${template.title} as a habit`} onClick={() => void add(template)}>{template.title}<Icon name="add" /></button>}
                {template.checklist_items.filter((item) => !item.track_as_habit).map((item) => (
                  <button type="button" key={item.id} disabled={saving} className={`${control} w-full justify-between gap-3 pl-6 text-left hover:bg-surface-container-low dark:hover:bg-dark-surface-container`}
                    aria-label={`Track ${item.title} from ${template.title} as a habit`} onClick={() => void add(template, item.id)}>
                    {item.title}<Icon name="add" />
                  </button>
                ))}
              </li>
            ))}
          </ul>
        ) : <p className={`mt-4 text-sm ${muted}`}>{templates?.length ? 'All active recurring tasks and checklist items are tracked.' : 'No active recurring tasks to track.'}</p>
      )}
      <Link to={recurringPath} className={`${neutralControl} mt-4`}>Recurring tasks</Link>
    </HabitDialog>
  )
}
