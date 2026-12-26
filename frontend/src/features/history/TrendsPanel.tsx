import { useEffect, useState } from 'react'
import { api } from '../../lib/api'
import { canAdvanceTrendRange, dayCountLabel, OTHER_SERIES_COLOR, shiftTrendRange, showsCurrentTrendRange, trendChartData, trendDuration, trendRangeDayCount, trendRangeHeading, type TrendNode, type TrendRange, type TrendsReport } from './trends'
import { errorMessage } from '../../lib/errors'
import { CustomRangePicker } from './CustomRangePicker'
import { TrendsChart } from './TrendsChart'

type Period = 'day' | 'week' | 'month' | 'custom'
type Drill = (name: string, days: Record<string, number>, range: TrendRange) => void
// A Day range always has exactly one contributing day, so it offers no drill-through.
type NodeDrill = ((name: string, days: Record<string, number>) => void) | null
const arrow = 'grid size-9 shrink-0 place-items-center rounded-full text-xl text-on-surface hover:bg-surface-container disabled:opacity-30 dark:text-dark-on-surface dark:hover:bg-dark-surface-container'
const control = 'rounded-full bg-surface-container-low px-4 py-2 text-sm text-on-surface dark:bg-dark-surface-container dark:text-dark-on-surface'

export function TrendsPanel({ active, onDrill, initialRange }: { active: boolean; onDrill: Drill; initialRange?: { start: string; end: string } }) {
  const [period, setPeriod] = useState<Period>(initialRange ? 'custom' : 'week')
  const [anchor, setAnchor] = useState('')
  const [custom, setCustom] = useState(initialRange ?? { start: '', end: '' })
  const [report, setReport] = useState<TrendsReport | null>(null)
  const [today, setToday] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [retry, setRetry] = useState(0)
  const [showPlanned, setShowPlanned] = useState(true)
  const customError = period !== 'custom' ? ''
    : !custom.start || !custom.end ? 'Choose a start and end date.'
    : custom.start > custom.end ? 'Start date must be on or before end date.'
    : ''
  useEffect(() => {
    if (!active) return
    if (period === 'custom' && customError) { setLoading(false); setError(''); return }
    const controller = new AbortController()
    let current = true
    let newest = 0, shown = 0
    async function load() {
      const request = ++newest
      setLoading(true)
      setError('')
      try {
        const query = new URLSearchParams({ period })
        if (anchor) query.set('anchor', anchor)
        if (period === 'custom') { query.set('start', custom.start); query.set('end', custom.end) }
        const value = await api.trends(query, controller.signal)
        // Refreshes overlap, so an older response must not replace a newer one.
        if (current && request > shown) { shown = request; setReport(value); setToday(value.today) }
      } catch (e) {
        if (!current || request !== newest) return
        setError(errorMessage(e, 'Unable to load recorded time'))
        // The server rejects a range beyond Today, so read Today separately to let Choose days correct it.
        if (period === 'custom') void api.health().then(health => {
          if (current && request === newest) setToday(health.today)
        }).catch(() => {})
      } finally { if (current && request === newest) setLoading(false) }
    }
    void load()
    const timer = setInterval(() => { if (document.visibilityState !== 'hidden') void load() }, 60_000)
    const focus = () => { void load() }
    window.addEventListener('focus', focus)
    return () => { current = false; controller.abort(); clearInterval(timer); window.removeEventListener('focus', focus) }
  }, [active, period, anchor, custom.start, custom.end, customError, retry])

  const current = showsCurrentTrendRange(period, anchor, today)
  const currentLabel = period === 'day' ? 'Today' : `This ${period}`

  function select(next: Period) {
    if (next === period) return
    if (next === 'custom' && (!custom.start || !custom.end)) {
      if (!report) return
      setCustom({ start: report.start, end: report.end > report.today ? report.today : report.end })
    }
    setReport(null)
    setPeriod(next)
  }
  function shift(step: number) {
    if (!report) return
    if (step > 0 && !canAdvanceTrendRange(report.start, period, report.today)) return
    setAnchor(shiftTrendRange(report.start, period, step))
    setReport(null)
  }
  return <section className="space-y-5 pb-10" aria-label="Recorded time by Task Type">
    <div className="flex flex-col gap-3 border-b border-outline-variant/30 pb-4 dark:border-dark-outline-variant md:flex-row md:items-center">
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1 min-[480px]:flex-nowrap">
        {/* One width in both states so the arrows never move. Below 480px the heading takes its own line above them. */}
        {period === 'custom' ? <CustomRangePicker start={custom.start} end={custom.end} today={today}
          onChange={(start, end) => {
            if (start !== custom.start || end !== custom.end) setReport(null)
            setCustom({ start, end })
            setRetry(x => x + 1)
          }} /> : <>
          <button type="button" onClick={() => { setAnchor(''); setReport(null); setRetry(x => x + 1) }} className={`inline-flex h-10 w-[10.5rem] shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-full px-4 text-sm ${current
            ? 'border border-planned-border bg-planned-surface text-on-surface dark:border-planned-dark-border dark:bg-planned-dark-surface dark:text-dark-on-surface'
            : 'bg-planned text-surface-container-lowest dark:bg-planned-dark'}`}>
            <span aria-hidden className="material-symbols-outlined text-[16px]">{current ? 'check' : 'calendar_today'}</span>
            {current ? currentLabel : `Go to ${currentLabel.toLowerCase()}`}
          </button>
          <button className={arrow} aria-label={`Previous ${period}`} disabled={!report} onClick={() => shift(-1)}>‹</button>
          <button className={arrow} aria-label={`Next ${period}`} disabled={!report || !canAdvanceTrendRange(report.start, period, report.today)} onClick={() => shift(1)}>›</button>
        </>}
        <p className={`order-first mb-1 min-w-0 basis-full truncate font-headline min-[480px]:order-none min-[480px]:mb-0 min-[480px]:basis-auto text-xl font-light tracking-tight tabular-nums ${period === 'custom' ? 'min-[480px]:ml-3' : 'min-[480px]:ml-1'}`}>
          {period === 'custom'
            ? <>{trendRangeHeading(period, custom.start, custom.end, today)}<span className="ml-2 font-body text-sm tracking-normal text-on-surface-variant dark:text-dark-on-surface-variant">· {dayCountLabel(trendRangeDayCount({ period, ...custom }))}</span></>
            : report ? trendRangeHeading(period, report.start, report.end, report.today) : '…'}
        </p>
      </div>
      <div role="group" aria-label="Time range" className="flex shrink-0 rounded-full bg-surface-container-low p-1 dark:bg-dark-surface-container md:ml-auto">
        {(['day', 'week', 'month', 'custom'] as const).map(option => <button key={option} type="button" aria-pressed={period === option} disabled={option === 'custom' && !report && !custom.start} onClick={() => select(option)}
          className={`flex-1 rounded-full px-2.5 py-1.5 text-sm disabled:opacity-40 ${period === option ? 'bg-surface-container-lowest text-on-surface shadow-sm dark:bg-dark-surface-container-highest dark:text-dark-on-surface' : 'text-on-surface-variant dark:text-dark-on-surface-variant'}`}>{option[0].toUpperCase() + option.slice(1)}</button>)}
      </div>
    </div>
    {customError && <p role="alert" className="text-sm text-on-error-container">{customError}</p>}
    {loading && <p role="status" className="text-sm text-on-surface-variant">Updating recorded time…</p>}
    {error && <div role="alert"><p>{error}</p><button className={control} onClick={() => setRetry(x => x + 1)}>Retry</button></div>}
    {report && <TrendsReportBody report={report} showPlanned={showPlanned} onShowPlanned={setShowPlanned}
      onDrill={period === 'day' ? null : (name, days) => onDrill(name, days, { period, start: report.start, end: report.end })} />}
  </section>
}

const muted = 'text-on-surface-variant dark:text-dark-on-surface-variant'
const shareColumn = 'w-[20%] shrink-0 pr-2 sm:w-[28%] xl:w-[220px]'
const timeColumn = 'w-14 shrink-0 sm:w-24'
const percentColumn = 'w-12 shrink-0 sm:w-16'

function TrendsReportBody({ report, showPlanned, onShowPlanned, onDrill }: {
  report: TrendsReport
  showPlanned: boolean
  onShowPlanned: (show: boolean) => void
  onDrill: NodeDrill
}) {
  const data = trendChartData(report)
  const plannedTotal = Object.values(data.planned).reduce((sum, seconds) => sum + seconds, 0)
  const planDifference = report.duration_seconds - plannedTotal
  const colors = new Map(data.series.map(series => [series.path, series.color]))
  const value = 'font-headline text-xl font-semibold tracking-tight sm:text-2xl'
  return <>
    <dl className="grid grid-cols-2 gap-3 border-b border-outline-variant/40 pb-4 tabular-nums sm:grid-cols-3 sm:gap-5">
      <div>
        <dt className={`text-xs font-medium ${muted}`}>Recorded time</dt>
        <dd className={value} data-testid="trends-total">{trendDuration(report.duration_seconds)}</dd>
        <dd className={`text-xs ${muted}`}>{report.timezone} · {data.activeDays} active {data.activeDays === 1 ? 'day' : 'days'}</dd>
      </div>
      <div>
        <dt className={`text-xs font-medium ${muted}`}>Daily average</dt>
        <dd className={value}>{data.activeDays ? trendDuration(data.average) : '—'}</dd>
        <dd className={`text-xs ${muted}`}>Active days only</dd>
      </div>
      {report.planned_minutes && <div>
        <dt className={`text-xs font-medium ${muted}`}>Planned total</dt>
        <dd className={value}>{trendDuration(plannedTotal)}</dd>
        {plannedTotal > 0 && <dd className={`text-xs ${muted}`}>{planDifference > 0 ? '+' : planDifference < 0 ? '−' : ''}{trendDuration(Math.abs(planDifference))} vs plan{report.end > report.today ? ' through Today' : ''}</dd>}
      </div>}
    </dl>
    {(report.duration_seconds > 0 || plannedTotal > 0) && <TrendsChart key={`${report.start}:${report.end}`} report={report} data={data} showPlanned={showPlanned} onShowPlanned={onShowPlanned} />}
    {report.types.length === 0 ? <p className={muted}>No recorded time in this range.</p> : <div>
      <div className={`flex items-center pb-2 text-xs ${muted}`}>
        <h2 className="flex-1">Task Type</h2><span className={shareColumn}>Share</span><span className={`${timeColumn} text-right`}>Actual</span><span className={`${percentColumn} text-right`}>%</span>
      </div>
      <div className="divide-y divide-outline-variant/40 border-y border-outline-variant/40">
        {report.types.map(node => <div key={node.path}><TypeNode node={node} total={report.duration_seconds} depth={0} onDrill={onDrill} colors={colors} /></div>)}
      </div>
    </div>}
  </>
}

// One ledger row: tree guides and a chevron slot for depth, then fixed Share, Time and % columns.
// Every bar shares the range-total scale; top-level rows are taller and heavier than their children.
function TypeNode({ node, total, depth, onDrill, colors }: { node: TrendNode; total: number; depth: number; onDrill: NodeDrill; colors: Map<string, string> }) {
  const [expanded, setExpanded] = useState(false)
  const direct = node.path.endsWith('/')
  const drillName = direct ? `Directly under ${node.path.slice(0, -1)}` : node.path
  const children = [...node.children]
  if (node.direct_seconds > 0 && node.children.length) children.push({ ...node, path: `${node.path}/`, name: `Directly under ${node.name}`, duration_seconds: node.direct_seconds, days: node.direct_days, children: [] })
  children.sort((a, b) => b.duration_seconds - a.duration_seconds || a.path.localeCompare(b.path))
  const percentage = node.duration_seconds / total * 100
  const top = depth === 0
  const label = <>
    {Array.from({ length: Math.min(depth, 4) }, (_, i) => <span key={i} aria-hidden className="flex w-2 shrink-0 justify-center self-stretch sm:w-[18px]"><span className="w-px bg-outline-variant dark:bg-dark-outline-variant" /></span>)}
    <span aria-hidden className={`material-symbols-outlined w-[22px] shrink-0 text-[18px] ${muted}`}>{node.children.length ? expanded ? 'expand_more' : 'chevron_right' : ''}</span>
    <span className={`min-w-0 flex-1 truncate ${top ? 'text-[15px] font-medium' : 'text-sm'} ${direct ? `italic ${muted}` : ''}`}>{direct ? '(direct)' : node.name}</span>
    <span aria-hidden className={shareColumn}><span className={`block ${top ? 'h-2' : 'h-[5px]'} overflow-hidden rounded-full bg-surface-container-low dark:bg-dark-surface-container`}><span className="block h-full" style={{ width: `${percentage}%`, backgroundColor: colors.get(direct ? node.path.slice(0, -1) : node.path) ?? OTHER_SERIES_COLOR }} /></span></span>
  </>
  const totals = <>
    <span className={`${timeColumn} text-right ${top ? 'text-sm font-medium' : 'text-[13px]'}`}>{trendDuration(node.duration_seconds)}</span>
    <span className={`${percentColumn} text-right text-xs ${muted}`}>{percentage.toFixed(1)}%</span>
  </>
  return <>
    <div className={`flex items-stretch ${top ? 'min-h-[3.25rem]' : 'min-h-10'}`}>
      {node.children.length || onDrill ? <button className="flex min-w-0 flex-1 items-center text-left" aria-label={direct ? node.name : undefined} aria-expanded={node.children.length ? expanded : undefined} onClick={() => node.children.length ? setExpanded(!expanded) : onDrill?.(drillName, node.days)}>
        {label}
      </button> : <div className="flex min-w-0 flex-1 items-center">{label}</div>}
      {onDrill ? <button className="flex shrink-0 items-center tabular-nums" aria-label={`Show contributing days for ${node.name}`} onClick={() => onDrill(drillName, node.days)}>
        {totals}
      </button> : <div className="flex shrink-0 items-center tabular-nums">{totals}</div>}
    </div>
    {expanded && children.map(child => <TypeNode key={child.path} node={child} total={total} depth={depth + 1} onDrill={onDrill} colors={colors} />)}
  </>
}
