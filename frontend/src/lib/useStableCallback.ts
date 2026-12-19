import { useCallback, useLayoutEffect, useRef } from 'react'

/**
 * Returns a function with a fixed identity that always calls the latest `fn`.
 * Use it for event handlers passed to memoized rows. Do not call the result
 * during render: it sees the previous render's `fn` until the commit.
 */
export function useStableCallback<A extends unknown[], R>(fn: (...args: A) => R): (...args: A) => R {
  const latest = useRef(fn)
  useLayoutEffect(() => {
    latest.current = fn
  })
  return useCallback((...args: A) => latest.current(...args), [])
}
