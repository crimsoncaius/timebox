import { useState } from 'react'
import { dayCountLabel, shiftTrendRange, trendDuration, trendRangeDayCount, trendRangeHeading, type trendChartData, type TrendsReport } from './trends'

const PAGE_DAYS = 31
const TICKS = [0, 1, 2, 3, 4]
const fullDate = new Intl.DateTimeFormat('en-GB', { dateStyle: 'full', timeZone: 'UTC' })
const shortDate = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const weekday = new Intl.DateTimeFormat('en-GB', { weekday: 'short', timeZone: 'UTC' })

export function TrendsChart({ report, data, showPlanned, onShowPlanned }: {
  report: TrendsReport
  data: ReturnType<typeof trendChartData>
  showPlanned: boolean
  onShowPlanned: (show: boolean) => void
}) {
  const [pageFromEnd, setPageFromEnd] = useState(0)
  const { series, planned, recorded, average } = data
  const length = trendRangeDayCount({ period: '', start: report.start, end: report.end })
  const lastIndex = length - 1 - pageFromEnd * PAGE_DAYS
  const firstIndex = Math.max(0, lastIndex + 1 - PAGE_DAYS)
  const days = Array.from({ length: lastIndex - firstIndex + 1 }, (_, i) => shiftTrendRange(report.start, 'day', firstIndex + i))
  const maxRecorded = Object.values(recorded).reduce((max, seconds) => Math.max(max, seconds), 0)
  const maxPlanned = Object.values(planned).reduce((max, seconds) => Math.max(max, seconds), 0)
  const hoursPerTick = Math.max(1, Math.ceil(Math.max(maxRecorded, maxPlanned) / (4 * 3600)))
  const scale = 4 * hoursPerTick * 3600
  const percent = (seconds: number) => `${seconds / scale * 100}%`

  return <section aria-label="Daily recorded time" className="rounded-lg border border-outline-variant/40 bg-surface-container-lowest px-2 py-3 sm:px-4">
    <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <h2 className="text-sm font-semibold">Daily recorded time</h2>
      {maxPlanned > 0 && <label className="flex items-center gap-2 text-xs text-on-surface-variant">
        <input type="checkbox" checked={showPlanned} onChange={event => onShowPlanned(event.target.checked)} className="accent-planned" />
        Show planned outline
      </label>}
    </div>
    {series.length > 0 && <ul aria-label="Task Types in chart" className="mb-3 flex flex-wrap gap-x-3 gap-y-1 text-xs text-on-surface-variant">
      {series.map(group => <li key={group.path} className="inline-flex items-center gap-1.5 wrap-anywhere"><span aria-hidden className="size-2 shrink-0 rounded-full" style={{ backgroundColor: group.color }} />{group.label}</li>)}
    </ul>}
    {length > PAGE_DAYS && <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-on-surface-variant">
      <button type="button" disabled={firstIndex === 0} onClick={() => setPageFromEnd(pageFromEnd + 1)} className="min-h-8 hover:underline disabled:opacity-40">Earlier days</button>
      <span aria-live="polite">{trendRangeHeading('custom', days[0], days[days.length - 1], report.today)} · {dayCountLabel(days.length)}</span>
      <button type="button" disabled={pageFromEnd === 0} onClick={() => setPageFromEnd(pageFromEnd - 1)} className="min-h-8 hover:underline disabled:opacity-40">Later days</button>
    </div>}
    <div className="flex min-w-0 items-start gap-2 text-[11px] tabular-nums text-on-surface-variant">
      <div aria-hidden className="relative h-48 w-6 shrink-0 text-right sm:h-60">
        {TICKS.map(tick => <span key={tick} className="absolute right-0 translate-y-1/2" style={{ bottom: `${tick * 25}%` }}>{tick * hoursPerTick}h</span>)}
      </div>
      <div role="region" aria-label="Daily bar chart, scroll to see more days" tabIndex={days.length > 7 ? 0 : undefined} className="min-w-0 flex-1 overflow-x-auto">
        <div className="relative grid" style={{ minWidth: `${days.length * 2.125}rem`, gridTemplateColumns: `repeat(${days.length}, minmax(0, 1fr))` }}>
          <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-48 sm:h-60">
            {TICKS.map(tick => <span key={tick} className="absolute inset-x-0 border-t border-outline-variant/35" style={{ bottom: `${tick * 25}%` }} />)}
          </div>
          {days.map(iso => {
            const date = new Date(`${iso}T00:00:00Z`)
            const actual = recorded[iso] ?? 0
            const plan = planned[iso] ?? 0
            const segments = series.filter(group => group.days[iso] > 0)
            const label = iso > report.today ? `${fullDate.format(date)}, upcoming` : [fullDate.format(date), iso === report.today && 'Today', `${trendDuration(actual)} recorded`,
              showPlanned && maxPlanned > 0 && `${trendDuration(plan)} planned`,
              ...segments.map(segment => `${segment.label} ${trendDuration(segment.days[iso])}`)].filter(Boolean).join(', ')
            return <div key={iso} role="img" aria-label={label} title={label} className="relative min-w-0 text-center">
              <div className="relative mx-auto h-48 w-4/5 max-w-14 sm:h-60">
                {showPlanned && plan > 0 && <span className="absolute inset-x-0 bottom-0 rounded-t border border-dashed border-planned bg-planned-surface" style={{ height: percent(plan) }} />}
                {actual > 0 && <div className="absolute inset-x-[16%] bottom-0 flex flex-col-reverse overflow-hidden rounded-t-sm" style={{ height: percent(actual) }}>
                  {segments.map(segment => <span key={segment.path} style={{ height: `${segment.days[iso] / actual * 100}%`, backgroundColor: segment.color }} />)}
                </div>}
              </div>
              <span aria-hidden className={`block pt-1 leading-tight ${iso === report.today ? 'font-semibold text-planned' : ''}`}>
                {length <= 7 ? <><span className="sm:hidden">{weekday.format(date)}</span><span className="hidden sm:inline">{weekday.format(date)} </span><span className="block sm:inline">{date.getUTCDate()}</span></> : shortDate.format(date)}
              </span>
            </div>
          })}
          {average > 0 && <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-48 sm:h-60">
            <div className="absolute inset-x-0 border-t border-dashed border-on-surface-variant/75" style={{ bottom: percent(average) }}>
              <span className="sticky left-1 inline-block -translate-y-full rounded-sm bg-surface-container-lowest px-1 font-medium">Avg {trendDuration(average)}</span>
            </div>
          </div>}
        </div>
      </div>
    </div>
  </section>
}
