import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { BlockLane, DayRead, TimeBlock, TimeBlockPatch } from '../lib/api'
import {
  formatMinuteLabel24,
  formatTimeRangeGcal12,
  SLOT_MINUTES,
} from '../lib/time'
import { blockRangeAvailable, clippedEdgeResize, moveObstacles, movePlacement } from '../lib/blockPlacement'
import { datedRange, elapsedMinutes, intervalOnDay, type ExactInterval } from '../lib/blockInterval'
import { sameBlockTime } from './BlockTimeFieldsRange'
import type { TimeBlockLike } from '../lib/time'
import { blockPrimaryIdentity, blockSecondaryIdentity } from '../lib/blockIdentity'
import { formatBlockDuration } from '../lib/duration'
import { formatTaskTypePathParts } from '../lib/taskTypePaths'
import './DayTimeline.css'

/** Ignore tiny jitter before moving a block. */
const SWIPE_AXIS_DEAD_ZONE_PX = 8

type DragState = {
  kind: 'resize' | 'move'
  start: number
  end: number
  interval?: ExactInterval
  error?: string
}

export function TimeBlockCard({
  day,
  block,
  lane,
  visibleStartMin,
  visibleEndMin,
  slotHeightPx,
  readOnly,
  timeEditingDisabled: suppliedTimeEditingDisabled = false,
  sameLaneBlocks,
  resizeMinStartMinute,
  resizeMaxEndMinute,
  getMinuteFromClientY,
  onPatch,
  onBlockClick,
  onDragSessionChange,
  isSelected = false,
  onPlacementError,
  running = false,
}: {
  day?: Pick<DayRead, 'date' | 'meta'>
  block: TimeBlock
  lane: BlockLane
  visibleStartMin: number
  /** End of the visible lane (exclusive); used to clamp moves to the rendered window. */
  visibleEndMin: number
  slotHeightPx: number
  readOnly: boolean
  timeEditingDisabled?: boolean
  sameLaneBlocks: TimeBlockLike[]
  resizeMinStartMinute: number
  resizeMaxEndMinute: number
  /** Fractional lane minute, so a resize can round only the distance travelled. */
  getMinuteFromClientY: (clientY: number) => number
  onPatch: (patch: TimeBlockPatch) => Promise<void>
  /** Return false to abort (e.g. user cancelled discard). */
  onBlockClick?: () => boolean | void
  /** Fires when a move or resize drag session begins/ends (for global UI such as disabling inspector hit-testing). */
  onDragSessionChange?: (active: boolean) => void
  onPlacementError?: (message: string) => void
  /** True when this block is the active editor target (matches `selectedBlockId` on the day). */
  isSelected?: boolean
  running?: boolean
}) {
  const timeEditingDisabled = suppliedTimeEditingDisabled || running || !!block.google_calendar
  const date = day?.date
  const timezone = day?.meta.timezone
  const blockDay = useMemo(() => date && timezone ? { date, timezone } : undefined, [date, timezone])
  const whole = useMemo(() => blockDay && intervalOnDay(blockDay, block), [blockDay, block])
  const [drag, setDrag] = useState<DragState | null>(null)
  const [pendingLayout, setPendingLayout] = useState<{
    placement: DragState
    source: TimeBlock
  } | null>(null)
  const latest = useRef({ block, blockDay, sameLaneBlocks, visibleStartMin, visibleEndMin, onPatch, onPlacementError })
  useEffect(() => { latest.current = { block, blockDay, sameLaneBlocks, visibleStartMin, visibleEndMin, onPatch, onPlacementError } },
    [block, blockDay, sameLaneBlocks, visibleStartMin, visibleEndMin, onPatch, onPlacementError])
  const dragRef = useRef<DragState | null>(drag)
  const suppressClickRef = useRef(false)
  /** After a successful pointer-down select, skip the redundant click event. */
  const suppressNextClickSelectRef = useRef(false)

  useEffect(() => {
    setPendingLayout((pending) => {
      if (!pending) return pending
      if (!sameBlockTime(pending.source, block)) {
        return null
      }
      return pending
    })
  }, [block])

  const placement = drag ?? pendingLayout?.placement
  const displayStart = placement?.start ?? block.start_minute
  const displayEnd = placement?.end ?? block.end_minute
  const originalStart = displayStart === block.start_minute
  const originalEnd = displayEnd === block.end_minute
  const layoutStart = originalStart ? block.start_position ?? displayStart : displayStart
  const layoutEnd = originalEnd ? block.end_position ?? displayEnd : displayEnd
  const displayTop = ((layoutStart - visibleStartMin) / SLOT_MINUTES) * slotHeightPx
  const displayHeight = ((layoutEnd - layoutStart) / SLOT_MINUTES) * slotHeightPx
  const heightPx = Math.max(displayHeight, 1)

  const endDrag = useCallback(() => {
    const d = dragRef.current
    dragRef.current = null
    setDrag(null)
    if (!d) return
    try {
      const { start, end, interval } = d
      if (d.error) {
        latest.current.onPlacementError?.(d.error)
        return
      }
      const layoutChanged = start !== block.start_minute || end !== block.end_minute
      if (end <= start || (!interval && !layoutChanged)) return
      const others = latest.current.sameLaneBlocks.filter(b => b.id !== block.id)
      if (
        !sameBlockTime(block, latest.current.block) || latest.current.blockDay !== blockDay ||
        !blockRangeAvailable(d.kind === 'move' ? moveObstacles(others, interval) : others, start, end,
          latest.current.visibleStartMin, latest.current.visibleEndMin, 1)
      ) {
        latest.current.onPlacementError?.('That time is no longer available')
        return
      }
      if (layoutChanged) setPendingLayout({ placement: d, source: block })
      void latest.current.onPatch(interval ?? { start_minute: start, end_minute: end }).catch(() => {
        setPendingLayout(null)
      })
    } finally {
      onDragSessionChange?.(false)
    }
  }, [block, blockDay, onDragSessionChange])

  const cancelDrag = useCallback(() => {
    const wasDragging = dragRef.current != null
    dragRef.current = null
    setDrag(null)
    if (wasDragging) onDragSessionChange?.(false)
  }, [onDragSessionChange])

  const startResize = useCallback(
    (edge: 'start' | 'end', e: React.PointerEvent) => {
      if (e.button !== 0) return
      e.stopPropagation()
      e.preventDefault()
      const el = e.currentTarget as HTMLElement
      const pointerId = e.pointerId
      const grabY = e.clientY
      const grabMinute = getMinuteFromClientY(grabY)
      const resizeClipped = day && clippedEdgeResize(day, block, edge)
      const initial: DragState = {
        kind: 'resize',
        start: block.start_minute,
        end: block.end_minute,
      }
      dragRef.current = initial
      setDrag(initial)
      onDragSessionChange?.(true)

      const resizeAt = (clientY: number): DragState => {
        // The grip sits inside the card. Only vertical displacement changes the saved edge.
        const delta = clientY === grabY ? 0 : Math.round(getMinuteFromClientY(clientY) - grabMinute)
        if (!delta) return initial
        if (resizeClipped) return { ...initial, ...resizeClipped(delta) }
        if (edge === 'start') {
          const start = Math.max(resizeMinStartMinute, visibleStartMin, Math.min(initial.start + delta, initial.end - 1))
          return { ...initial, start }
        }
        const end = Math.min(resizeMaxEndMinute, visibleEndMin, Math.max(initial.end + delta, initial.start + 1))
        return { ...initial, end }
      }
      const onMove = (ev: PointerEvent) => {
        if (ev.pointerId !== pointerId) return
        const next = resizeAt(ev.clientY)
        dragRef.current = next
        setDrag(next)
      }
      const cleanup = () => {
        window.removeEventListener('pointermove', onMove)
        window.removeEventListener('pointerup', onUp)
        window.removeEventListener('pointercancel', onCancel)
        el.removeEventListener('lostpointercapture', onLostPointerCapture)
      }
      const onUp = (ev: PointerEvent) => {
        if (ev.pointerId !== pointerId) return
        cleanup()
        try {
          el.releasePointerCapture(pointerId)
        } catch {
          /* ignore */
        }
        if (ev.clientY === grabY) dragRef.current = initial
        endDrag()
      }
      const onCancel = (ev: PointerEvent) => {
        if (ev.pointerId !== pointerId) return
        cleanup()
        cancelDrag()
      }
      const onLostPointerCapture = (ev: PointerEvent) => {
        if (ev.pointerId !== pointerId) return
        cleanup()
        cancelDrag()
      }
      window.addEventListener('pointermove', onMove)
      window.addEventListener('pointerup', onUp)
      window.addEventListener('pointercancel', onCancel)
      el.addEventListener('lostpointercapture', onLostPointerCapture)
      el.setPointerCapture(pointerId)
    },
    [
      block,
      cancelDrag,
      day,
      endDrag,
      getMinuteFromClientY,
      onDragSessionChange,
      resizeMaxEndMinute,
      resizeMinStartMinute,
      visibleStartMin,
      visibleEndMin,
    ],
  )

  const onBodyPointerDown = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>) => {
      if (e.button !== 0) return
      e.stopPropagation()
      if (onBlockClick && e.pointerType !== 'touch') {
        if (onBlockClick() === false) return
        suppressNextClickSelectRef.current = true
      }
      if (timeEditingDisabled) return
      const el = e.currentTarget
      const pointerId = e.pointerId
      const pointerDownX = e.clientX
      const pointerDownY = e.clientY
      const originStart = block.start_minute
      const originEnd = block.end_minute
      let bodyGesture: 'none' | 'move' = 'none'
      const anchorMinute = getMinuteFromClientY(pointerDownY)

      const cleanupWindow = () => {
        window.removeEventListener('pointermove', onPointerMove)
        window.removeEventListener('pointerup', onPointerUp)
        window.removeEventListener('pointercancel', onPointerCancel)
        el.removeEventListener('lostpointercapture', onLostPointerCapture)
      }

      const onPointerMove = (ev: PointerEvent) => {
        if (ev.pointerId !== pointerId) return
        const dx = ev.clientX - pointerDownX
        const dy = ev.clientY - pointerDownY

        if (bodyGesture === 'none') {
          if (Math.abs(dx) < SWIPE_AXIS_DEAD_ZONE_PX && Math.abs(dy) < SWIPE_AXIS_DEAD_ZONE_PX) return
          bodyGesture = 'move'
          const initialMove: DragState = {
            kind: 'move',
            start: originStart,
            end: originEnd,
          }
          dragRef.current = initialMove
          setDrag(initialMove)
          onDragSessionChange?.(true)
          try {
            el.setPointerCapture(pointerId)
          } catch {
            /* ignore */
          }
        }

        const deltaMin = ev.clientY === pointerDownY ? 0 : Math.round(getMinuteFromClientY(ev.clientY) - anchorMinute)
        const current = latest.current
        const obstacles = current.sameLaneBlocks.filter(b => b.id !== block.id)
        const next: DragState = {
          kind: 'move', ...movePlacement(whole, block, deltaMin, obstacles, current.visibleStartMin, current.visibleEndMin),
        }
        dragRef.current = next
        setDrag(next)
      }

      const onPointerUp = (ev: PointerEvent) => {
        if (ev.pointerId !== pointerId) return
        cleanupWindow()
        if (bodyGesture !== 'none') {
          try {
            el.releasePointerCapture(ev.pointerId)
          } catch {
            /* ignore */
          }
          suppressClickRef.current = true
          if (ev.clientY === pointerDownY || !el.isConnected) return cancelDrag()
          endDrag()
        }
      }

      const onPointerCancel = (ev: PointerEvent) => {
        if (ev.pointerId !== pointerId) return
        cleanupWindow()
        suppressClickRef.current = true
        if (bodyGesture !== 'none') {
          suppressClickRef.current = true
          cancelDrag()
        }
      }

      const onLostPointerCapture = (ev: PointerEvent) => {
        if (ev.pointerId !== pointerId) return
        cleanupWindow()
        if (bodyGesture !== 'none') {
          suppressClickRef.current = true
          cancelDrag()
        }
      }

      window.addEventListener('pointermove', onPointerMove)
      window.addEventListener('pointerup', onPointerUp)
      window.addEventListener('pointercancel', onPointerCancel)
      el.addEventListener('lostpointercapture', onLostPointerCapture)
    },
    [
      block,
      whole,
      cancelDrag,
      endDrag,
      getMinuteFromClientY,
      onBlockClick,
      onDragSessionChange,
      timeEditingDisabled,
    ],
  )

  const displayLabel = blockPrimaryIdentity(block)
  const secondaryLabel = blockSecondaryIdentity(block)
  const invalidMove = drag?.error
  const interval = placement?.interval
  const displayed = interval && blockDay ? intervalOnDay(blockDay, interval) : whole
  const showDates = whole?.clipped && (placement?.kind !== 'resize' || !!interval && displayed?.clipped)
  const timeRangeLabel = showDates && displayed
    ? datedRange(displayed.day.date, displayed.start, displayed.end)
    : formatTimeRangeGcal12(displayStart, displayEnd)
  const visibleTimeRange = running ? `${formatMinuteLabel24(Math.floor(displayStart))} – Now` : timeRangeLabel
  const savedDuration = block.duration_minutes
  let duration = Math.floor(displayEnd) - Math.floor(displayStart)
  if (interval) {
    duration = elapsedMinutes(interval)
  } else if (savedDuration != null && (originalStart || originalEnd)) {
    // An unchanged edge may lie outside this Day. Keep its hidden time in the resize preview.
    duration = savedDuration + (displayEnd - block.end_minute) - (displayStart - block.start_minute)
  }
  const durationLabel = formatBlockDuration(duration)
  const contentDensity = heightPx < 18 ? 'marker' : heightPx < 36 ? 'compact' : heightPx < 60 ? 'standard' : 'expanded'
  const canResize = !readOnly && !timeEditingDisabled && drag?.kind !== 'move' && (heightPx >= 64 || drag?.kind === 'resize')
  const content = contentDensity === 'marker' ? null : (
    <span data-block-content className="day-block-content">
      <span className="day-block-name">
        {running && <span className="day-block-live-dot" aria-hidden />}
        <span data-block-title className="truncate">{displayLabel}</span>
      </span>
      {invalidMove ? <span data-block-time>{invalidMove}</span> : (
        <span data-block-time>
          {contentDensity !== 'compact' && <span data-block-range>{visibleTimeRange}</span>}
          {(contentDensity !== 'standard' || running) && <span data-block-duration>{durationLabel}{running ? ' live' : ''}</span>}
          {contentDensity === 'standard' && !running && <span className="day-block-narrow-duration" data-block-duration>{durationLabel}</span>}
        </span>
      )}
      {contentDensity === 'expanded' && secondaryLabel && (
        <span data-block-context className="truncate" title={secondaryLabel}>{formatTaskTypePathParts(secondaryLabel).leafLabel}</span>
      )}
    </span>
  )

  return (
    <div
      data-block
      data-block-id={block.id}
      data-block-lane={lane}
      data-running={running || undefined}
      data-invalid={invalidMove ? 'true' : undefined}
      data-selected={isSelected ? 'true' : undefined}
      data-dragging={drag != null || undefined}
      data-drag-kind={drag?.kind}
      data-dated={showDates || undefined}
      data-content-density={contentDensity}
      className="day-block absolute inset-x-1 flex flex-col rounded-md"
      style={{
        top: displayTop,
        height: heightPx,
      }}
    >
      {drag?.kind === 'move' && whole?.clipped && createPortal(
        <div role="status" aria-label="Moving block"
          className={`pointer-events-none fixed top-2 left-1/2 z-[100] w-max max-w-[95vw] -translate-x-1/2 rounded-lg bg-surface px-3 py-2 text-xs font-medium tabular-nums shadow-md dark:bg-dark-surface ${heightPx >= 60 && !invalidMove ? 'xl:hidden' : ''}`}>
          {invalidMove ?? `${timeRangeLabel} · ${durationLabel}`}
        </div>, document.body)}
      {canResize && (
        <button
          type="button"
          aria-label="Resize block start"
          className="day-resize-handle absolute top-0"
          onPointerDown={(e) => startResize('start', e)}
        />
      )}
      {readOnly ? (
        <div className="relative flex min-h-0 min-w-0 flex-1 overflow-hidden text-left">
          {content}
        </div>
      ) : (
        <button
          type="button"
          aria-label={`Edit ${lane} block`}
          aria-description={[displayLabel, secondaryLabel, timeRangeLabel, durationLabel, running ? 'Tracking live' : null].filter(Boolean).join(', ')}
          className={`relative flex min-h-0 min-w-0 flex-1 touch-none overflow-hidden rounded-[inherit] border-0 bg-transparent text-left select-none ${
            timeEditingDisabled ? 'cursor-pointer' : drag?.kind === 'move' ? 'cursor-grabbing' : 'cursor-grab'
          }`}
          onPointerDown={onBodyPointerDown}
          onClick={(e) => {
            e.stopPropagation()
            if (suppressClickRef.current) {
              e.preventDefault()
              suppressClickRef.current = false
              suppressNextClickSelectRef.current = false
              return
            }
            if (suppressNextClickSelectRef.current) {
              e.preventDefault()
              suppressNextClickSelectRef.current = false
              return
            }
            onBlockClick?.()
          }}
        >
          {content}
        </button>
      )}
      {canResize && (
        <button
          type="button"
          aria-label="Resize block end"
          className="day-resize-handle absolute bottom-0"
          onPointerDown={(e) => startResize('end', e)}
        />
      )}
    </div>
  )
}
