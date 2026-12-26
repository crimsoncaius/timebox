import { useCallback, useEffect, useRef, useState } from 'react'

export type UndoOpportunity = {
  id: number
  title: string
  detail?: string
  label: string
  ariaLabel: string
  kind: 'trash' | 'completion' | 'recording' | 'switch' | 'block-time'
  targetId: number
  progressLabel?: string
  failureLabel?: string
  undo: () => Promise<void>
}

/** Reopening a Task withdraws its completion Undo on every surface. Pass each ID the Task is known by. */
export function retireCompletionUndo(taskIds: number[]) {
  window.dispatchEvent(new CustomEvent('timebox:task-reopened', { detail: taskIds }))
}

/** One in-memory slot per surface. An offer consumes the previous opportunity. */
export function useUndoNotice() {
  const [notice, setNotice] = useState<UndoOpportunity | null>(null)
  const nextId = useRef(1)
  const owner = useRef({})
  useEffect(() => {
    const offered = (event: Event) => { if ((event as CustomEvent).detail !== owner.current) setNotice(null) }
    const reopened = (event: Event) => setNotice(current =>
      current?.kind === 'completion' && (event as CustomEvent<number[]>).detail.includes(current.targetId) ? null : current)
    window.addEventListener('timebox:undo-offered', offered)
    window.addEventListener('timebox:task-reopened', reopened)
    return () => {
      window.removeEventListener('timebox:undo-offered', offered)
      window.removeEventListener('timebox:task-reopened', reopened)
    }
  }, [])
  const offer = useCallback((opportunity: Omit<UndoOpportunity, 'id'>) => {
    window.dispatchEvent(new CustomEvent('timebox:undo-offered', { detail: owner.current }))
    setNotice({ ...opportunity, id: nextId.current++ })
  }, [])
  const dismiss = useCallback((id?: number) => setNotice(current => id == null || current?.id === id ? null : current), [])
  return { notice, offer, dismiss }
}
