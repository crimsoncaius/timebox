import { storedDevice } from '../notificationDevice'
import { multiUser, plannerSession } from '../plannerSession'

function apiPrefix(): string {
  return import.meta.env.VITE_API_BASE_URL || '/api'
}

export function protocolHeaders(): Record<string, string> {
  if (multiUser) return { 'X-Timebox-Platform': 'web', 'X-Timebox-Protocol': 'activity-online-v1', Authorization: `Bearer ${plannerSession()!.accessToken()}` }
  const key = sessionStorage.getItem('timebox.api-key')
  return { 'X-Timebox-Protocol': 'activity-online-v1', ...(key ? { 'X-API-Key': key } : {}) }
}

/** Avoid hung "Loading today…" when the API is down or the dev proxy cannot connect. */
const DEFAULT_FETCH_TIMEOUT_MS = 12_000

function timeoutSignal(ms: number): AbortSignal {
  if (typeof AbortSignal !== 'undefined' && 'timeout' in AbortSignal) {
    return AbortSignal.timeout(ms)
  }
  const c = new AbortController()
  setTimeout(() => c.abort(new DOMException('The operation timed out.', 'TimeoutError')), ms)
  return c.signal
}

function mergeSignals(user: AbortSignal | null | undefined, timeout: AbortSignal): AbortSignal {
  if (!user) return timeout
  if (typeof AbortSignal !== 'undefined' && 'any' in AbortSignal) {
    return AbortSignal.any([user, timeout])
  }
  const c = new AbortController()
  const forward = (s: AbortSignal) => {
    if (s.aborted) {
      c.abort(s.reason)
      return
    }
    s.addEventListener('abort', () => c.abort(s.reason), { once: true })
  }
  forward(user)
  forward(timeout)
  return c.signal
}

function isAbortError(e: unknown): boolean {
  return (
    (e instanceof DOMException && e.name === 'AbortError') ||
    (e instanceof Error && e.name === 'TimeoutError')
  )
}

/** HTTP error from the API with status and a readable message (parsed FastAPI `detail`). */
export class ApiHttpError extends Error {
  readonly status: number
  readonly detailMessage: string

  constructor(status: number, detailMessage: string) {
    super(detailMessage)
    this.name = 'ApiHttpError'
    this.status = status
    this.detailMessage = detailMessage
  }
}

/** The server refused this exact write. Any other failure leaves its outcome unknown. */
export const isWriteRejection = (error: unknown): error is ApiHttpError =>
  error instanceof ApiHttpError && [400, 404, 409, 422].includes(error.status)

function formatFastApiDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (item && typeof item === 'object' && 'msg' in item) {
          return String((item as { msg: unknown }).msg)
        }
        return JSON.stringify(item)
      })
      .join('; ')
  }
  if (detail && typeof detail === 'object') return JSON.stringify(detail)
  return 'Request failed'
}

function parseApiErrorBody(text: string): string {
  const trimmed = text.trim()
  if (!trimmed) return 'Request failed'
  try {
    const data = JSON.parse(trimmed) as { detail?: unknown }
    if ('detail' in data && data.detail !== undefined) return formatFastApiDetail(data.detail)
  } catch {
    /* keep raw */
  }
  return trimmed
}

export async function apiResponse(path: string, init?: RequestInit, timeoutMs = DEFAULT_FETCH_TIMEOUT_MS): Promise<Response> {
  const session = plannerSession()
  const timeout = mergeSignals(session?.signal, timeoutSignal(timeoutMs))
  const headers = protocolHeaders()
  const device = storedDevice()
  if (path.startsWith('/assistant/') && device?.owner === (session?.accountId ?? 'local')) {
    headers['X-Timebox-Installation'] = device.installation
  }
  const send = () => fetch(`${apiPrefix()}${path}`, {
    ...init,
    ...(session && { redirect: 'error', cache: 'no-store' }),
    signal: mergeSignals(init?.signal, timeout),
    headers: { 'Content-Type': 'application/json', ...init?.headers, ...headers },
  })
  const preview = path.endsWith('/preview') || path.endsWith('/merge-preview') || path.endsWith('/recommendation')
  const guarded = !preview && session && (import.meta.env.VITE_BATTLE_PLAN_SYNC ?? '1') === '1' && init?.method &&
    init.method !== 'GET' && /^\/(tasks|projects|subtasks|days|task-types|recurring-templates|time-goals|habits|google-calendar|activity\/reporting-timezone)(\/|$)/.test(path)
  const sync = guarded ? (await import('../../features/battle-plan/plannerSync')).plannerSync : undefined
  if (sync && (/^\/(tasks|task-types|projects|subtasks)\/-/.test(path) || (typeof init?.body === 'string' && /"(task_id|parent_id|task_type_id|project_id)"\s*:\s*-/.test(init.body)))) throw Error('Wait for this planner item to sync.')
  const response = sync ? await sync.withDrainedQueue(send) : await send()
  if (sync && response.ok) sync.retry()
  session?.signal.throwIfAborted()
  if (session && (response.status === 401 || response.status === 403) && headers.Authorization === `Bearer ${session.accessToken()}`) {
    session.recheck()
  }
  return response
}

async function request(path: string, init?: RequestInit, timeoutMs?: number): Promise<Response> {
  let res: Response
  try {
    res = await apiResponse(path, init, timeoutMs)
  } catch (e) {
    if (isAbortError(e)) {
      throw new Error(
        'Timebox is taking too long to respond. Check your connection and try again.',
      )
    }
    if (e instanceof TypeError) throw new Error('Cannot reach Timebox. Check your connection and try again.', { cause: e })
    throw e
  }
  if (!res.ok) {
    const text = await res.text()
    throw new ApiHttpError(res.status, parseApiErrorBody(text || res.statusText))
  }
  return res
}

export async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  return (await request(path, init)).json() as Promise<T>
}

export async function fetchVoid(path: string, init?: RequestInit): Promise<void> {
  await request(path, init)
}

export async function fetchExport(): Promise<Blob> {
  return (await request('/account/export', undefined, 120_000)).blob()
}
