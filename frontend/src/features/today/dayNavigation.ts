import { createContext, useContext, useLayoutEffect, type RefObject } from 'react'

export const DayNavigation = createContext<RefObject<(() => boolean) | null> | null>(null)

export function useDayNavigation(canLeave: () => boolean, pending: boolean) {
  const guardRef = useContext(DayNavigation)
  useLayoutEffect(() => {
    if (!guardRef || !pending) return
    guardRef.current = canLeave
    const beforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = true
    }
    window.addEventListener('beforeunload', beforeUnload)
    return () => {
      guardRef.current = null
      window.removeEventListener('beforeunload', beforeUnload)
    }
  }, [guardRef, canLeave, pending])
  return guardRef !== null
}
