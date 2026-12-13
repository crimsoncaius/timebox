import { useEffect, useId, useRef, type ReactNode } from 'react'
import type { DayViewPreferences } from './dayViewPreferences'

export function DayViewOptions({ preferences, onChange, zoom, onZoomChange, onResetZoom, onClose, storageError, id, children }: {
  preferences: DayViewPreferences
  onChange: (section: keyof DayViewPreferences, value: boolean) => void
  zoom: number
  onZoomChange: (zoom: number) => void
  onResetZoom: () => void
  onClose: () => void
  storageError: string | null
  id?: string
  children?: ReactNode
}) {
  const ref = useRef<HTMLDivElement>(null)
  const titleId = useId()
  useEffect(() => {
    const previous = document.activeElement
    ref.current?.querySelector<HTMLElement>('[role="switch"]')?.focus({ preventScroll: true })
    return () => {
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true })
    }
  }, [])
  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Element && !event.target.closest('[data-day-view]')) onClose()
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      onClose()
    }
    document.addEventListener('pointerdown', onPointerDown, true)
    document.addEventListener('keydown', onKeyDown, true)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true)
      document.removeEventListener('keydown', onKeyDown, true)
    }
  }, [onClose])
  return <div ref={ref} id={id} role="dialog" aria-labelledby={titleId}
    className="absolute top-full right-0 z-10 mt-1.5 max-h-[calc(100dvh-8rem)] w-[min(19rem,calc(100vw-1.5rem))] overflow-y-auto rounded-xl border border-outline-variant/35 bg-white p-3 text-on-surface shadow-md dark:border-dark-outline-variant dark:bg-[#151413] dark:text-dark-on-surface">
      <h2 id={titleId} className="font-headline text-xl font-medium tracking-tight">Day view</h2>
      <div className="mt-2 divide-y divide-outline-variant/30 dark:divide-dark-outline-variant">
        {children}
        {([['calendar', 'Calendar', 'calendar_today'], ['tracking', 'Activity Tracking', 'play_arrow']] as const).map(([key, label, icon]) =>
          <button key={key} type="button" role="switch" aria-checked={preferences[key]} onClick={() => onChange(key, !preferences[key])}
            className="flex min-h-10 w-full items-center gap-2 rounded-sm text-left focus-visible:outline-2 focus-visible:outline-planned">
            <span aria-hidden className="material-symbols-outlined text-xl text-on-surface-variant dark:text-dark-on-surface-variant">{icon}</span>
            <span className="flex-1 text-sm font-medium">{label}</span>
            <span aria-hidden className={`flex h-6 w-10 shrink-0 items-center rounded-full border px-1 ${preferences[key] ? 'justify-end border-planned bg-planned dark:border-planned-dark dark:bg-planned-dark' : 'border-outline-variant bg-surface-container-low dark:border-dark-outline-variant dark:bg-dark-surface-container'}`}>
              <span className={`size-3.5 rounded-full ${preferences[key] ? 'bg-white dark:bg-dark-surface' : 'bg-on-surface-variant dark:bg-dark-on-surface-variant'}`} />
            </span>
          </button>)}
        <div className="flex min-h-10 items-center justify-between gap-3">
          <label htmlFor="day-view-zoom" className="text-sm font-medium">Zoom</label>
          <input id="day-view-zoom" type="range" min={0.5} max={12} step="any" value={zoom}
            aria-valuetext={`${zoom.toFixed(1)} times`}
            onChange={event => onZoomChange(Number(event.target.value))}
            onKeyDown={event => {
              if (event.key === 'ArrowUp' || event.key === 'ArrowRight' || event.key === 'ArrowDown' || event.key === 'ArrowLeft') {
                event.preventDefault()
                const increase = event.key === 'ArrowUp' || event.key === 'ArrowRight'
                onZoomChange(Math.min(12, Math.max(0.5, zoom * (increase ? 1.2 : 1 / 1.2))))
              }
            }}
            className="min-w-0 w-36 accent-planned focus-visible:outline-2 focus-visible:outline-planned dark:accent-planned-dark" />
        </div>
        <button type="button" disabled={zoom === 1} onClick={onResetZoom}
          className="flex min-h-10 w-full items-center gap-2 rounded-sm text-left focus-visible:outline-2 focus-visible:outline-planned disabled:opacity-50">
          <span aria-hidden className="material-symbols-outlined text-xl text-on-surface-variant dark:text-dark-on-surface-variant">restart_alt</span>
          <span className="flex-1 text-sm font-medium">Reset zoom</span>
          <span className="text-sm tabular-nums text-on-surface-variant dark:text-dark-on-surface-variant">{zoom.toFixed(1)}×</span>
        </button>
      </div>
      <p className="mt-2 text-xs text-on-surface-variant dark:text-dark-on-surface-variant">Activity Tracking keeps running when hidden.</p>
      {storageError && <p role="alert" className="mt-3 text-sm">{storageError}</p>}
      <button type="button" onClick={onClose} className="mt-3 min-h-9 w-full rounded-md border border-outline-variant/40 text-sm font-medium hover:bg-surface-container-low focus-visible:outline-2 focus-visible:outline-planned dark:border-dark-outline-variant dark:hover:bg-dark-surface-container">Done</button>
  </div>
}
