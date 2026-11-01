/** 统一 API 客户端：带 access token、401 自动刷新、错误标准化。 */

const ACCESS_KEY = 'aidrama.access'
const REFRESH_KEY = 'aidrama.refresh'

export type ApiErrorBody = {
  code: string
  message: string
  detail?: unknown
  hint?: string
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly detail?: unknown
  readonly hint?: string

  constructor(status: number, body: ApiErrorBody) {
    super(body.message)
    this.name = 'ApiError'
    this.status = status
    this.code = body.code
    this.detail = body.detail
    this.hint = body.hint
  }
}

function parseResponse(text: string): unknown {
  if (!text) return null
  try {
    return JSON.parse(text) as unknown
  } catch {
    return text
  }
}

function errorBody(status: number, statusText: string, payload: unknown): ApiErrorBody {
  if (payload && typeof payload === 'object' && 'message' in payload) {
    return payload as ApiErrorBody
  }
  const message = typeof payload === 'string' && payload.trim() ? payload.trim() : statusText
  return { code: `http_${status}`, message: message || `HTTP ${status}` }
}

export const tokens = {
  get access() {
    return localStorage.getItem(ACCESS_KEY)
  },
  get refresh() {
    return localStorage.getItem(REFRESH_KEY)
  },
  save(access: string, refresh: string) {
    localStorage.setItem(ACCESS_KEY, access)
    localStorage.setItem(REFRESH_KEY, refresh)
  },
  clear() {
    localStorage.removeItem(ACCESS_KEY)
    localStorage.removeItem(REFRESH_KEY)
  },
}

type RefreshResult = {
  access_token: string
  refresh_token: string
}

let refreshing: Promise<boolean> | null = null

async function tryRefresh(): Promise<boolean> {
  const rt = tokens.refresh
  if (!rt) return false
  refreshing ??= (async () => {
    try {
      const res = await fetch('/api/v1/auth/refresh', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: rt }),
      })
      if (!res.ok) {
        tokens.clear()
        return false
      }
      const data = (await res.json()) as RefreshResult
      tokens.save(data.access_token, data.refresh_token)
      return true
    } catch {
      return false
    } finally {
      refreshing = null
    }
  })()
  return refreshing
}

export async function request<T>(
  path: string,
  init: RequestInit = {},
  retryOn401 = true,
): Promise<T> {
  const headers = new Headers(init.headers)
  if (!headers.has('Content-Type') && init.body) {
    headers.set('Content-Type', 'application/json')
  }
  const access = tokens.access
  if (access) headers.set('Authorization', `Bearer ${access}`)

  const res = await fetch(`/api/v1${path}`, { ...init, headers })

  if (res.status === 401 && retryOn401 && (await tryRefresh())) {
    return request<T>(path, init, false)
  }

  if (res.status === 204) return undefined as T

  const text = await res.text()
  const payload = parseResponse(text)

  if (!res.ok) {
    throw new ApiError(res.status, errorBody(res.status, res.statusText, payload))
  }
  if (typeof payload === 'string') {
    throw new ApiError(502, { code: 'invalid_response', message: '服务器返回格式错误' })
  }
  return payload as T
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) }),
  patch: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PATCH', body: body === undefined ? undefined : JSON.stringify(body) }),
  put: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PUT', body: body === undefined ? undefined : JSON.stringify(body) }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),

  /** multipart 上传：不能手动设 Content-Type，交给浏览器带 boundary。 */
  upload: async <T>(path: string, form: FormData): Promise<T> => {
    const headers = new Headers()
    const access = tokens.access
    if (access) headers.set('Authorization', `Bearer ${access}`)

    let res = await fetch(`/api/v1${path}`, { method: 'POST', body: form, headers })
    if (res.status === 401 && (await tryRefresh())) {
      const retryHeaders = new Headers()
      const next = tokens.access
      if (next) retryHeaders.set('Authorization', `Bearer ${next}`)
      res = await fetch(`/api/v1${path}`, { method: 'POST', body: form, headers: retryHeaders })
    }

    const text = await res.text()
    const payload = parseResponse(text)
    if (!res.ok) {
      throw new ApiError(res.status, errorBody(res.status, res.statusText, payload))
    }
    if (typeof payload === 'string') {
      throw new ApiError(502, { code: 'invalid_response', message: '服务器返回格式错误' })
    }
    return payload as T
  },
}
