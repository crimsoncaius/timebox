import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Layout } from '../../components/Layout'
import { api, type TimeGoal, type TimeGoalsWeek } from '../../lib/api'
import { formatBlockDuration } from '../../lib/duration'
import { TimeGoalDeleteDialog, TimeGoalEditor } from './TimeGoalDialog'
import { defaultGoalStart, formatGoalDate, formatGoalRange, shiftGoalDate } from './goalDates'

const secondaryButton = 'min-h-11 rounded-lg bg-surface-container-low px-3 py-2 text-sm font-medium hover:bg-surface-container-high disabled:opacity-40'
const primaryButton = 'min-h-11 rounded-lg bg-planned px-4 py-2 text-sm font-medium text-white disabled:opacity-40 dark:text-[#0a1f3d]'
const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

type GoalAction = { kind: 'create' } | { kind: 'edit' | 'delete'; goal: TimeGoal }
type LoadError = { message: string } & (
  { kind: 'week'; week?: string } | { kind: 'period'; goalId: number; date: string }
)

function outcomeLabel(period: TimeGoal['period']) {
  switch (period.outcome) {
    case 'met': return 'Met'
    case 'missed': return 'Missed'
    case 'upcoming': return 'Upcoming'
    case 'excused': return 'Excused · goal ended'
    case 'in_progress':
      return `${formatBlockDuration(Math.ceil(period.target_minutes - period.duration_seconds / 60))} to go`
  }
}

function GoalCard({ goal, week, pending, blocked, onSelect, onEdit, onDelete }: {
  goal: TimeGoal
  week: TimeGoalsWeek
  pending: 'week' | number | null
  blocked: boolean
  onSelect: (goalId: number, date: string) => void
  onEdit: () => void
  onDelete: () => void
}) {
  const { period } = goal
  const cadence = goal.interval === 1 ? `Every ${goal.unit}` : `Every ${goal.interval} ${goal.unit}s`
  const credited = formatBlockDuration(period.duration_seconds / 60)
  const target = formatBlockDuration(period.target_minutes)
  const blockTime = new Intl.DateTimeFormat(undefined, {
    month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: week.timezone,
  })

  return (
    <details className="group rounded-2xl bg-surface-container-lowest px-4 py-5 shadow-[0_0_24px_rgba(45,52,53,0.04)] sm:px-6">
      <summary className="cursor-pointer list-none space-y-3 rounded-md focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-planned [&::-webkit-details-marker]:hidden">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="wrap-break-word font-headline text-xl font-light">{goal.task_type}</h2>
            <p className="mt-1 text-sm text-on-surface-variant">{formatGoalRange(period.start, period.end)} · {cadence}</p>
          </div>
          <span className="material-symbols-outlined shrink-0 text-on-surface-variant group-open:rotate-180" aria-hidden="true">expand_more</span>
        </div>
        <div className="flex flex-wrap justify-between gap-2 text-sm tabular-nums">
          <span>{credited} / {target}</span>
          <span className={period.outcome === 'met' ? 'text-actual' : 'text-on-surface-variant'}>{outcomeLabel(period)}</span>
        </div>
        <progress
          className="block h-1.5 w-full overflow-hidden rounded-full [&::-moz-progress-bar]:bg-actual [&::-webkit-progress-bar]:bg-surface-container-high [&::-webkit-progress-value]:bg-actual"
          aria-label={`${goal.task_type} progress`}
          aria-valuetext={`${credited} of ${target}`}
          max={period.target_minutes * 60}
          value={Math.min(period.duration_seconds, period.target_minutes * 60)}
        />
        {goal.end_date ? (
          <p className="text-xs text-on-surface-variant">Ended {formatGoalDate(goal.end_date)}</p>
        ) : goal.next_target_minutes !== null ? (
          <p className="text-xs text-on-surface-variant">Target changes to {formatBlockDuration(goal.next_target_minutes)} on {formatGoalDate(goal.next_target_date)}.</p>
        ) : null}
      </summary>
      <div className="mt-5 space-y-5 border-t border-outline-variant/20 pt-5">
        <div className="grid grid-cols-7 gap-1 sm:gap-2" role="group" aria-label={`Periods for ${goal.task_type}`}>
          {weekdays.map((label, index) => {
            const date = shiftGoalDate(week.week_start, index)
            const active = date >= goal.start_date && date <= week.today && (!goal.end_date || date <= goal.end_date)
            const selected = active && date >= period.start && date <= period.end
            const duration = formatBlockDuration((goal.days[date] ?? 0) / 60)
            return (
              <button key={date} type="button"
                aria-label={`${formatGoalDate(date)}${active ? `, ${duration}` : ''}`}
                aria-pressed={selected} disabled={blocked || !active}
                onClick={() => onSelect(goal.id, date)}
                className={`min-h-14 min-w-0 rounded-lg px-1 py-2 text-center text-xs tabular-nums focus-visible:outline-2 focus-visible:outline-planned disabled:opacity-50 ${selected
                  ? 'bg-planned-surface text-planned ring-1 ring-inset ring-planned-border'
                  : 'bg-surface-container-low text-on-surface-variant hover:bg-surface-container-high'}`}
              >
                <span className="block">{label}</span>
                <span className="mt-1 block wrap-break-word font-medium">{active ? duration : '–'}</span>
              </button>
            )
          })}
        </div>
        {pending === goal.id && <p role="status" className="text-sm text-on-surface-variant">Loading period…</p>}
        <section aria-label="Actual Blocks" aria-busy={pending === goal.id}>
          <h3 className="font-headline text-lg font-light">Actual Blocks</h3>
          {period.blocks.length === 0 ? (
            <p className="mt-2 text-sm text-on-surface-variant">No recorded time in this period.</p>
          ) : (
            <>
              <ul className="mt-2 divide-y divide-outline-variant/20">
                {[...period.blocks].reverse().map(block => (
                  <li key={block.id} className="flex justify-between gap-3 py-3 text-sm">
                    <div className="min-w-0 wrap-break-word">
                      <span>{block.name.trim() || block.task_type}</span>
                      <p className="mt-1 text-xs text-on-surface-variant">
                        {blockTime.format(new Date(block.start_at))} · {block.end_at ? blockTime.format(new Date(block.end_at)) : 'Running'}
                      </p>
                      <p className="text-xs text-on-surface-variant">{block.task_type}</p>
                    </div>
                    <span className="shrink-0 tabular-nums">{formatBlockDuration(block.credited_seconds / 60)}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-xs text-on-surface-variant">Durations show time credited within this period.</p>
            </>
          )}
        </section>
        <div className="flex flex-wrap gap-2">
          {goal.end_date === null && <button type="button" disabled={blocked} className={secondaryButton} onClick={onEdit}>Edit goal</button>}
          <button type="button" disabled={blocked} className={`${secondaryButton} text-error`} onClick={onDelete}>Delete goal</button>
        </div>
      </div>
    </details>
  )
}

export function TimeGoalsPage() {
  const [report, setReport] = useState<TimeGoalsWeek | null>(null)
  const [pending, setPending] = useState<'week' | number | null>('week')
  const [error, setError] = useState<LoadError | null>(null)
  const [action, setAction] = useState<GoalAction | null>(null)
  const request = useRef<AbortController | null>(null)
  const anchors = useRef<{ week: string; dates: Map<number, string> } | null>(null)
  const [params, setParams] = useSearchParams()
  const selectedWeek = params.get('week') || undefined
  const showWeek = (week?: string) => setParams(week ? { week } : {})

  const loadWeek = useCallback(async (week?: string) => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    const signal = controller.signal
    setPending('week')
    setError(null)
    try {
      const next = await api.listTimeGoals(week, signal)
      if (signal.aborted) return
      const selection = anchors.current
      if (selection?.week === next.week_start) {
        next.goals = await Promise.all(next.goals.map(goal => {
          const anchor = selection.dates.get(goal.id)
          return anchor ? api.getTimeGoalPeriod(goal.id, anchor, next.week_start, signal) : goal
        }))
      }
      if (signal.aborted) return
      if (selection?.week !== next.week_start) anchors.current = { week: next.week_start, dates: new Map() }
      setReport(next)
    } catch (cause) {
      if (!signal.aborted) setError({
        kind: 'week', week, message: cause instanceof Error ? cause.message : 'Could not load Time Goals.',
      })
    } finally {
      if (!signal.aborted) {
        request.current = null
        setPending(null)
      }
    }
  }, [])

  useEffect(() => {
    void loadWeek(selectedWeek)
    return () => request.current?.abort()
  }, [loadWeek, selectedWeek])

  useEffect(() => {
    if (action || error) return
    const timer = window.setInterval(() => {
      if (!request.current && document.visibilityState === 'visible') void loadWeek(selectedWeek)
    }, 60_000)
    return () => window.clearInterval(timer)
  }, [action, error, loadWeek, selectedWeek])

  const selectPeriod = async (goalId: number, date: string) => {
    if (!report || request.current) return
    const controller = new AbortController()
    request.current = controller
    const signal = controller.signal
    setPending(goalId)
    setError(null)
    try {
      const goal = await api.getTimeGoalPeriod(goalId, date, report.week_start, signal)
      if (signal.aborted) return
      anchors.current?.dates.set(goalId, date)
      setReport({ ...report, goals: report.goals.map(row => row.id === goal.id ? goal : row) })
    } catch (cause) {
      if (!signal.aborted) setError({
        kind: 'period', goalId, date, message: cause instanceof Error ? cause.message : 'Could not load this period.',
      })
    } finally {
      if (!signal.aborted) {
        request.current = null
        setPending(null)
      }
    }
  }

  const afterSave = (goToCurrentWeek: boolean) => {
    setAction(null)
    if (goToCurrentWeek && selectedWeek) showWeek()
    else void loadWeek(selectedWeek)
  }
  const currentWeek = report && defaultGoalStart(report.today, 'week')
  const isCurrentWeek = currentWeek === report?.week_start
  const blocked = pending !== null || action !== null
  return (
    <Layout>
      <div className="max-w-3xl space-y-7 sm:space-y-9">
        <header className="flex flex-wrap items-center justify-between gap-4">
          <h1 className="font-headline text-[2.75rem] font-extralight leading-none tracking-tighter">Time Goals</h1>
          <button type="button" className={primaryButton} disabled={!report || blocked} onClick={() => setAction({ kind: 'create' })}>Add Time Goal</button>
        </header>
        {report && (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="font-headline text-lg font-light">{isCurrentWeek ? 'This week' : formatGoalRange(report.week_start, shiftGoalDate(report.week_start, 6))}</p>
              <p className="text-xs text-on-surface-variant">
                {isCurrentWeek && <>{formatGoalRange(report.week_start, shiftGoalDate(report.week_start, 6))} · </>}
                {report.timezone}
              </p>
            </div>
            <div className="flex items-center gap-2" role="group" aria-label="Week navigation">
              <button type="button" aria-label="Previous week" disabled={blocked || report.week_start <= report.earliest_week_start}
                className={secondaryButton} onClick={() => showWeek(shiftGoalDate(report.week_start, -7))}>
                <span className="material-symbols-outlined block" aria-hidden="true">chevron_left</span>
              </button>
              <button type="button" className={secondaryButton} disabled={blocked || isCurrentWeek} onClick={() => showWeek()}>This week</button>
              <button type="button" aria-label="Next week" disabled={blocked || isCurrentWeek}
                className={secondaryButton} onClick={() => {
                  const next = shiftGoalDate(report.week_start, 7)
                  showWeek(next === currentWeek ? undefined : next)
                }}>
                <span className="material-symbols-outlined block" aria-hidden="true">chevron_right</span>
              </button>
            </div>
          </div>
        )}
        {error && (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-surface-container-low p-4 text-sm text-error">
            <div>
              <p>{error.message}</p>
              {report && error.kind === 'week' && (
                <p className="mt-1 text-xs text-on-surface-variant">
                  Last updated {new Date(report.captured_at).toLocaleString(undefined, {
                    month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: report.timezone,
                  })} · {report.timezone}
                </p>
              )}
            </div>
            <button type="button" className={secondaryButton} onClick={() => {
              if (error.kind === 'week') void loadWeek(error.week)
              else void selectPeriod(error.goalId, error.date)
            }}>Retry</button>
          </div>
        )}
        {pending === 'week' && <p role="status" className="text-sm text-on-surface-variant">Loading Time Goals…</p>}
        {report && (report.goals.length === 0 ? (
          <div className="rounded-2xl bg-surface-container-low p-6">
            <h2 className="font-headline text-xl font-light">No Time Goals for this week</h2>
            <p className="mt-2 text-sm text-on-surface-variant">Choose a Task Type and a repeating target. Progress comes from your Actual Blocks.</p>
          </div>
        ) : (
          <div className="space-y-3">
            {report.goals.map(goal => (
              <GoalCard key={goal.id} goal={goal} week={report} pending={pending} blocked={blocked}
                onSelect={(id, date) => void selectPeriod(id, date)}
                onEdit={() => setAction({ kind: 'edit', goal })}
                onDelete={() => setAction({ kind: 'delete', goal })}
              />
            ))}
          </div>
        ))}
      </div>
      {report && action && (action.kind === 'delete' ? (
        <TimeGoalDeleteDialog goal={action.goal} onClose={() => setAction(null)} onDeleted={() => {
          anchors.current?.dates.delete(action.goal.id)
          setReport({ ...report, goals: report.goals.filter(goal => goal.id !== action.goal.id) })
          afterSave(false)
        }} />
      ) : (
        <TimeGoalEditor goal={action.kind === 'edit' ? action.goal : undefined} today={report.today} timezone={report.timezone}
          onClose={() => setAction(null)} onSaved={afterSave} />
      ))}
    </Layout>
  )
}
