import { useCallback, useEffect, useRef, useState } from 'react'
import type { BlockLane, DayRead, TimeBlock, TimeBlockPatch } from '../lib/api'
import {
  formatMinuteLabel24,
  formatTimeRangeGcal12,
  SLOT_MINUTES,
} from '../lib/time'
import { nearestBlockStart, NO_NEARBY_BLOCK_SPACE, blockRangeAvailable, clippedEdgeResize } from '../lib/blockPlacement'
import type { TimeBlockLike } from '../lib/time'
import { blockPrimaryIdentity, blockSecondaryIdentity } from '../lib/blockIdentity'
import { formatBlockDuration } from '../lib/duration'
import { formatTaskTypePathParts } from '../lib/taskTypePaths'
import './DayTimeline.css'

/** Ignore tiny jitter before moving a block. */
const SWIPE_AXIS_DEAD_ZONE_PX = 8

type DragState =
  | { kind: 'resize'; start: number; end: number; interval?: { start_at: string; end_at: string } }
  | { kind: 'move'; start: number; end: number; invalid?: boolean }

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
  recordDurationMinutes,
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
  /** Whole-record length of an Actual Block, which may extend beyond this Day. */
  recordDurationMinutes?: number
  running?: boolean
}) {
  const timeEditingDisabled = suppliedTimeEditingDisabled || running || !!block.google_calendar
  const [drag, setDrag] = useState<DragState | null>(null)
  const [pendingLayout, setPendingLayout] = useState<{
    start: number
    end: number
    sourceStart: number
    sourceEnd: number
  } | null>(null)
  const latest = useRef({ sameLaneBlocks, visibleStartMin, visibleEndMin, onPatch, onPlacementError })
  useEffect(() => { latest.current = { sameLaneBlocks, visibleStartMin, visibleEndMin, onPatch, onPlacementError } },
    [sameLaneBlocks, visibleStartMin, visibleEndMin, onPatch, onPlacementError])
  const dragRef = useRef<DragState | null>(drag)
  const suppressClickRef = useRef(false)
  /** After a successful pointer-down select, skip the redundant click event. */
  const suppressNextClickSelectRef = useRef(false)

  useEffect(() => {
    setPendingLayout((pending) => {
      if (!pending) return pending
      if (block.start_minute !== pending.sourceStart || block.end_minute !== pending.sourceEnd) {
        return null
      }
      return pending
    })
  }, [block.end_minute, block.start_minute])

  const displayStart = drag?.start ?? pendingLayout?.start ?? block.start_minute
  const displayEnd = drag?.end ?? pendingLayout?.end ?? block.end_minute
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
      const { start, end } = d
      if (d.kind === 'move' && d.invalid) {
        latest.current.onPlacementError?.(NO_NEARBY_BLOCK_SPACE)
        return
      }
      const interval = d.kind === 'resize' ? d.interval : undefined
      const layoutChanged = start !== block.start_minute || end !== block.end_minute
      if (end <= start || (!interval && !layoutChanged)) return
      if (
        !blockRangeAvailable(latest.current.sameLaneBlocks.filter(b => b.id !== block.id), start, end,
          latest.current.visibleStartMin, latest.current.visibleEndMin, 1)
      ) {
        latest.current.onPlacementError?.('That time is no longer available')
        return
      }
      if (layoutChanged) setPendingLayout({
        start,
        end,
        sourceStart: block.start_minute,
        sourceEnd: block.end_minute,
      })
      void latest.current.onPatch(interval ?? { start_minute: start, end_minute: end }).catch(() => {
        setPendingLayout(null)
      })
    } finally {
      onDragSessionChange?.(false)
    }
  }, [block.end_minute, block.id, block.start_minute, onDragSessionChange])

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
      const duration = originEnd - originStart
      let bodyGesture: 'none' | 'move' = 'none'
      let anchorMinute = 0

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
          anchorMinute = Math.round(getMinuteFromClientY(pointerDownY))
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

        const deltaMin = Math.round(getMinuteFromClientY(ev.clientY)) - anchorMinute
        const candidateRaw = originStart + deltaMin
        const current = latest.current
        const obstacles = current.sameLaneBlocks.filter(b => b.id !== block.id)
        const resolved = nearestBlockStart(obstacles, candidateRaw, duration,
          current.visibleStartMin, current.visibleEndMin, 1)
        const blockStart = resolved ?? candidateRaw
        const next: DragState = {
          kind: 'move', start: blockStart, end: blockStart + duration, invalid: resolved === null,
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
      block.end_minute,
      block.id,
      block.start_minute,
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
  const invalidMove = drag?.kind === 'move' && drag.invalid
  const timeRangeLabel = formatTimeRangeGcal12(displayStart, displayEnd)
  const visibleTimeRange = running ? `${formatMinuteLabel24(Math.floor(displayStart))} – Now` : timeRangeLabel
  const interval = drag?.kind === 'resize' ? drag.interval : undefined
  const savedDuration = recordDurationMinutes ?? block.duration_minutes
  let duration = Math.floor(displayEnd) - Math.floor(displayStart)
  if (interval) {
    duration = (Date.parse(interval.end_at) - Date.parse(interval.start_at)) / 60_000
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
      {invalidMove ? <span data-block-time>{NO_NEARBY_BLOCK_SPACE}</span> : (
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
      data-invalid={invalidMove || undefined}
      data-selected={isSelected ? 'true' : undefined}
      data-dragging={drag != null || undefined}
      data-drag-kind={drag?.kind}
      data-content-density={contentDensity}
      className="day-block absolute inset-x-1 flex flex-col rounded-md"
      style={{
        top: displayTop,
        height: heightPx,
      }}
    >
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
