import { linkedWorkout, useWorkouts, workoutHref } from '../workouts/useWorkouts'
import { Link } from 'react-router-dom'
import type { ChronicleDay } from '../../lib/api'
import { blockIdentityText, meaningfulTaskTypeName } from '../../lib/blockIdentity'
import { buildMonthGridUTC, formatMonthYearUTC } from './historyCalendar'
import { trendDuration } from './trends'

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const monthControl = 'grid h-9 min-w-9 place-items-center rounded-md px-2 text-sm hover:bg-surface-container disabled:opacity-40'

type ChronicleMonthGridProps = {
  year: number
  month: number
  today: string
  byDate: Map<string, ChronicleDay>
  onPrevMonth: () => void
  onNextMonth: () => void
  canNextMonth: boolean
  onThisMonth: () => void
  highlightedDays?: Record<string, number>
  highlightedType?: string
}

export function ChronicleMonthGrid({
  year, month, today, byDate, onPrevMonth, onNextMonth, canNextMonth, onThisMonth,
  highlightedDays, highlightedType,
}: ChronicleMonthGridProps) {
  const { snapshot } = useWorkouts()
  const cells = buildMonthGridUTC(year, month).map(cell => {
    const item = cell.inMonth ? byDate.get(cell.iso) : undefined
    const blocks = item?.actual_blocks ?? []
    return {
      ...cell, item, blocks,
      planned: (item?.planned_minutes ?? 0) * 60,
      // Sum the clipped intervals before formatting, including sub-minute recordings.
      actual: blocks.reduce((sum, block) =>
        sum + Math.round((block.duration_seconds ?? block.duration_minutes * 60) * 1e6), 0) / 1e6,
    }
  })
  const totalActual = cells.reduce((sum, cell) => sum + cell.actual, 0)
  const totalPlanned = cells.reduce((sum, cell) => sum + cell.planned, 0)
  const activeDays = cells.filter(cell => cell.blocks.length > 0).length
  const scale = Math.max(1, ...cells.map(cell => Math.max(cell.actual, cell.planned)))

  return (
    <div data-testid="chronicle-calendar">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-headline text-lg font-medium tracking-tight sm:text-xl" data-testid="chronicle-month-heading">
          {formatMonthYearUTC(year, month)}
        </h2>
        <div className="flex items-center gap-0.5 rounded-lg border border-outline-variant/40 px-0.5">
          <button type="button" onClick={onPrevMonth} className={monthControl} aria-label="Previous month">
            <span className="material-symbols-outlined text-lg" aria-hidden>chevron_left</span>
          </button>
          <button type="button" onClick={onThisMonth} className={monthControl}>This month</button>
          <button type="button" onClick={onNextMonth} disabled={!canNextMonth} className={monthControl} aria-label="Next month">
            <span className="material-symbols-outlined text-lg" aria-hidden>chevron_right</span>
          </button>
        </div>
      </div>

      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
        <p className="flex flex-wrap items-baseline gap-x-2 tabular-nums">
          <strong className="font-headline text-2xl font-semibold tracking-tight">{trendDuration(totalActual || (activeDays ? 1 : 0))}</strong>
          <span className="text-sm text-on-surface-variant">recorded across {activeDays} active {activeDays === 1 ? 'day' : 'days'} · {trendDuration(totalPlanned)} planned</span>
        </p>
        <div className="flex items-center gap-3 text-xs text-on-surface-variant">
          <span className="inline-flex items-center gap-1.5"><i aria-hidden className="h-1.5 w-3 rounded-full border border-planned bg-planned-surface" />Planned</span>
          <span className="inline-flex items-center gap-1.5"><i aria-hidden className="h-1.5 w-3 rounded-full bg-actual" />Actual</span>
        </div>
      </div>

      <div className="mb-1 grid grid-cols-7 text-xs font-medium text-on-surface-variant" aria-hidden>
        {WEEKDAYS.map(day => <span key={day} className="px-1.5 py-1 sm:px-2.5">{day}</span>)}
      </div>
      <div className="grid grid-cols-7 gap-px overflow-hidden rounded-lg border border-outline-variant/40 bg-outline-variant/40" data-testid="chronicle-month-grid">
        {cells.map(({ iso, dayOfMonth, inMonth, item, blocks, planned, actual }) => {
          const isToday = iso === today
          const contribution = highlightedDays?.[iso]
          const actualIdentity = blocks[0] ? blockIdentityText(blocks[0].actual_block) : null
          const moreCategories = new Set(blocks.slice(1).flatMap(block => meaningfulTaskTypeName(block.actual_block) ?? []))
          const firstCategory = blocks[0] ? meaningfulTaskTypeName(blocks[0].actual_block) : null
          if (firstCategory) moreCategories.delete(firstCategory)
          const actualDuration = trendDuration(actual || (blocks.length ? 1 : 0))
          // Only this month's activity is loaded. An adjacent date is unknown, and a contribution already proves activity.
          const noActivity = contribution === undefined && (inMonth ? 'no Chronicle activity' : 'Chronicle activity not loaded')
          const label = [iso, item ? `${item.planned_count} planned ${item.planned_count === 1 ? 'block' : 'blocks'}, ${item.actual_count} actual ${item.actual_count === 1 ? 'block' : 'blocks'}` : noActivity,
            item?.has_completion && 'Task completed', actualIdentity, blocks.length > 0 && `${actualDuration} recorded`, planned > 0 && `${trendDuration(planned)} planned`,
            contribution !== undefined && `${highlightedType}, ${trendDuration(contribution)}`].filter(Boolean).join(', ')

          const workouts = [...new Set(blocks.flatMap(({ actual_block }) => linkedWorkout(snapshot, actual_block.id) ?? []))]
          return (
            <div key={iso} className="flex min-w-0 flex-col bg-surface-container-lowest">
            <Link to={`/day/${iso}`} aria-current={isToday ? 'date' : undefined} aria-label={label} title={item ? label : undefined}
              data-testid={`chronicle-day-${iso}`}
              className={`flex min-h-20 flex-1 min-w-0 flex-col gap-1 px-1 py-1.5 tabular-nums focus-visible:z-10 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-planned sm:min-h-24 sm:px-2.5 ${
                isToday ? 'bg-planned-surface ring-2 ring-planned ring-inset' :
                inMonth ? 'bg-surface-container-lowest hover:bg-surface-container-low' : 'bg-surface [background-image:repeating-linear-gradient(135deg,var(--color-surface-container-low)_0_3px,transparent_3px_8px)]'} ${
                contribution !== undefined && !isToday ? 'ring-2 ring-on-surface-variant ring-inset' : ''}`}>
              <time dateTime={iso} className={`flex justify-between gap-0.5 text-xs font-semibold ${isToday ? 'flex-col items-start text-planned sm:flex-row sm:items-center' : 'text-on-surface-variant'}`}>
                {dayOfMonth}
                {isToday && <span className="rounded-full bg-planned px-1 py-px text-[9px] text-on-accent dark:text-on-accent-dark sm:px-1.5 sm:text-[10px]">Today</span>}
              </time>
              {contribution !== undefined ? <span className="min-w-0 text-[11px] leading-tight"><span className="block truncate">{highlightedType}</span>{trendDuration(contribution)}</span> : item && <>
                {(blocks.length > 0 || planned > 0) && <span className={`text-[11px] leading-tight font-semibold sm:text-sm ${blocks.length ? '' : 'text-planned'}`}>
                  {blocks.length ? actualDuration : trendDuration(planned)}
                </span>}
                {(actual > 0 || planned > 0) && <span aria-hidden className="grid gap-0.5">
                  <span className="h-1 overflow-hidden rounded-full bg-surface-container">
                    {planned > 0 && <span className="block h-full rounded-full border border-planned bg-planned-surface" style={{ width: `${planned / scale * 100}%` }} />}
                  </span>
                  <span className="h-1 overflow-hidden rounded-full bg-surface-container">
                    {actual > 0 && <span className="block h-full rounded-full bg-actual" style={{ width: `${actual / scale * 100}%` }} />}
                  </span>
                </span>}
                {actualIdentity && <span className="hidden min-w-0 items-center gap-1 text-[11px] text-on-surface-variant sm:flex">
                  <span className="truncate">{actualIdentity}</span>
                  {moreCategories.size > 0 && <span className="shrink-0" title={[...moreCategories].join(', ')}>+{moreCategories.size}</span>}
                </span>}
                {item.has_completion && !actualIdentity && <span className="text-actual" aria-hidden><span className="material-symbols-outlined text-[15px]">check</span></span>}
              </>}
            </Link>
            {workouts.map(workout => <Link key={workout.id} to={workoutHref(workout.id)}
              aria-label={'Open workout ' + workout.name + ' on ' + iso}
              className="truncate bg-done-tint px-1.5 py-1 text-xs text-done underline dark:bg-done-dark-tint dark:text-done-dark sm:px-2.5">{workout.name}</Link>)}
            </div>
          )
        })}
      </div>
    </div>
  )
}
