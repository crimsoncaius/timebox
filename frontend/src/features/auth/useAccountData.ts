import { useEffect, useState } from 'react'
import { ApiHttpError, fetchJson } from '../../lib/api/client'

export type Account = { email: string; admin: boolean; status: string; timezone: string }

export function useAccountData<T>(path: string) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState<unknown>()
  const [busy, setBusy] = useState(true)
  const [version, setVersion] = useState(0)

  function reload() {
    setError(undefined)
    setBusy(true)
    setVersion(previous => previous + 1)
  }

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    void fetchJson<T>(path, { signal }).then(value => {
      if (!signal.aborted) setData(value)
    }).catch(reason => {
      if (signal.aborted) return
      setData(undefined)
      setError(reason)
    }).finally(() => { if (!signal.aborted) setBusy(false) })
    return () => controller.abort()
  }, [path, version])

  async function run(action: () => Promise<void>, refresh = true) {
    if (busy) return
    setBusy(true)
    setError(undefined)
    try {
      await action()
      if (refresh) reload()
      else setBusy(false)
    } catch (reason) {
      if (reason instanceof ApiHttpError && reason.status === 428) setData(undefined)
      setError(reason)
      setBusy(false)
    }
  }

  return { data, busy, error, run, reload }
}
