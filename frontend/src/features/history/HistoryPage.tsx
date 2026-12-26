import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ContextualHelp } from '../../components/ContextualHelp'
import { Layout } from '../../components/Layout'
import { api, type ChronicleDay } from '../../lib/api'
import { ChronicleMonthGrid } from './ChronicleMonthGrid'
import { TrendsPanel } from './TrendsPanel'
import { ChronicleHighlight, type Highlight } from './ChronicleHighlight'
import { daysByDate, shiftMonth } from './historyCalendar'
import { errorMessage } from '../../lib/errors'

type CalendarMonth = { y: number; m: number }

function calendarMonthFromIso(value: string): CalendarMonth {
  const [y, m] = value.split('-').map(Number)
  return { y, m }
}

type ChronicleView = 'calendar' | 'trends'

export function HistoryPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const view: ChronicleView = searchParams.get('view') === 'trends' ? 'trends' : 'calendar'
  const start = searchParams.get('start') ?? '', end = searchParams.get('end') ?? ''
  const isoDay = /^\d{4}-\d{2}-\d{2}$/
  const initialTrendRange = view === 'trends' && isoDay.test(start) && isoDay.test(end) && start <= end ? { start, end } : undefined
  const date = searchParams.get('date') ?? ''
  const month = isoDay.test(date) ? date.slice(0, 7) : undefined
  const selectView = (next: ChronicleView) =>
    setSearchParams(current => {
      const params = new URLSearchParams(current)
      if (next === 'trends') params.set('view', next)
      else params.delete('view')
      params.delete('start')
      params.delete('end')
      return params
    }, { replace: true })
  const [highlight, setHighlight] = useState<Highlight | null>(null)
  const [rows, setRows] = useState<ChronicleDay[]>([])
  const [today, setToday] = useState('')
  const applicationMonth = today ? calendarMonthFromIso(today) : null
  const viewMonth = useMemo(() => month ? calendarMonthFromIso(month) : null, [month])
  const [retry, setRetry] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  // Trends can show recordings saved since this month loaded, so read it again whenever Calendar opens.
  useEffect(() => {
    if (view !== 'calendar') return
    let active = true
    void api.chronicleMonth(month).then((data) => {
      if (!active) return
      setRows(data.days)
      setToday(data.today)
      setError(null)
      setLoading(false)
    }).catch((cause) => {
      if (!active) return
      setError(errorMessage(cause, 'Failed to load Chronicle'))
      setLoading(false)
    })
    return () => { active = false }
  }, [month, view, retry])

  const visibleMonth = viewMonth ?? applicationMonth

  const byDate = useMemo(() => daysByDate(rows), [rows])

  const showMonth = useCallback((next: CalendarMonth | null) => {
    const target = next ? `${next.y}-${String(next.m).padStart(2, '0')}` : undefined
    if (target !== month) setLoading(true)
    setError(null)
    setSearchParams(target ? { date: `${target}-01` } : {}, { replace: true })
  }, [month, setSearchParams])

  const onPrevMonth = useCallback(() => {
    if (!visibleMonth) return
    const n = shiftMonth(visibleMonth.y, visibleMonth.m, -1)
    showMonth({ y: n.year, m: n.month })
  }, [visibleMonth, showMonth])

  const onNextMonth = useCallback(() => {
    if (!visibleMonth || !applicationMonth || visibleMonth.y > applicationMonth.y || (visibleMonth.y === applicationMonth.y && visibleMonth.m >= applicationMonth.m)) return
    const n = shiftMonth(visibleMonth.y, visibleMonth.m, 1)
    showMonth({ y: n.year, m: n.month })
  }, [visibleMonth, applicationMonth, showMonth])

  const retryMonth = useCallback(() => {
    setLoading(true)
    setError(null)
    setRetry(value => value + 1)
  }, [])
  const onThisMonth = useCallback(() => {
    if (viewMonth) showMonth(null)
    else if (error) retryMonth()
  }, [viewMonth, showMonth, error, retryMonth])

  return (
    <Layout mainClassName="w-full px-3 py-5 sm:px-8 lg:px-10">
      <section data-chronicle-toolbar className="mb-5 flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-outline-variant/40 pb-3 dark:border-dark-outline-variant">
        <div className="flex items-center gap-1.5">
          <h1 className="font-headline text-2xl font-medium tracking-tight text-on-surface">Chronicle</h1>
          {view === 'calendar' && <ContextualHelp title="Calendar">
            Browse planned, recorded, and completed days through today. Any date opens in Day.
          </ContextualHelp>}
        </div>
        <div role="tablist" aria-label="Chronicle view" className="flex rounded-lg bg-surface-container-low p-0.5 dark:bg-dark-surface-container">
          {(['calendar', 'trends'] as const).map((option) => (
            <button
              key={option}
              type="button"
              role="tab"
              aria-selected={view === option}
              onClick={() => selectView(option)}
              className={`rounded-md px-3 py-1.5 text-sm ${view === option ? 'bg-surface-container-lowest font-medium text-on-surface shadow-sm dark:bg-dark-surface-container-highest' : 'text-on-surface-variant dark:text-dark-on-surface-variant'}`}
            >
              {option === 'calendar' ? 'Calendar' : 'Trends'}
            </button>
          ))}
        </div>
      </section>

      <div hidden={view !== 'trends'}>
        <TrendsPanel active={view === 'trends'} initialRange={initialTrendRange} onDrill={(name, days, range) => {
          const latest = Object.keys(days).sort().at(-1)
          if (!latest) return
          setHighlight({ name, days, range })
          setLoading(true)
          setSearchParams({ date: latest }, { replace: true })
        }} />
      </div>
      {view === 'calendar' && <>
      {highlight && <ChronicleHighlight highlight={highlight} onBack={() => selectView('trends')} onClear={() => setHighlight(null)} />}
      {error && (
        <div role="alert" className="mb-6 rounded-xl border border-error-container bg-error-container/20 px-4 py-3 text-sm text-on-error-container">
          <p>{error}</p>
          <div className="mt-2 flex gap-4">
            <button type="button" className="min-h-10 underline" onClick={retryMonth}>Retry</button>
            <button type="button" className="min-h-10 underline" onClick={onThisMonth}>This month</button>
          </div>
        </div>
      )}

      {loading && <p className="text-on-surface-variant">Loading…</p>}

      {!loading && !error && rows.length === 0 && !highlight && (
        <p className="mb-10 text-on-surface-variant">No planned, recorded, or completed days this month.</p>
      )}

      {!loading && !error && visibleMonth && (
        <ChronicleMonthGrid
          year={visibleMonth.y}
          month={visibleMonth.m}
          today={today}
          byDate={byDate}
          highlightedDays={highlight?.days}
          highlightedType={highlight?.name}
          onPrevMonth={onPrevMonth}
          onNextMonth={onNextMonth}
          canNextMonth={applicationMonth != null && (visibleMonth.y < applicationMonth.y || (visibleMonth.y === applicationMonth.y && visibleMonth.m < applicationMonth.m))}
          onThisMonth={onThisMonth}
        />
      )}
      </>}
    </Layout>
  )
}
