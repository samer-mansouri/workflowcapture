import type { Credentials } from './types'

export const CREDENTIALS_KEY = 'workflowcapture.credentials'

export type ValidationDetail = {
  path: string
  message: string
}

export type ErrorCategory =
  | 'unauthorized'
  | 'provider_unavailable'
  | 'validation'
  | 'approval_required'
  | 'conflict'
  | 'not_found'
  | 'too_large'
  | 'network'
  | 'failure'

type ApiErrorBody = {
  code?: string
  message?: string
  errors?: unknown[]
  detail?: string | { code?: string; message?: string; errors?: unknown[] }
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly category: ErrorCategory
  readonly validationErrors: ValidationDetail[]

  constructor(
    message: string,
    options: {
      status: number
      code?: string
      category?: ErrorCategory
      validationErrors?: ValidationDetail[]
    },
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = options.status
    this.code = options.code || 'request_failed'
    this.category = options.category || 'failure'
    this.validationErrors = options.validationErrors || []
  }
}

export function loadCredentials(): Credentials | null {
  try {
    const raw = window.sessionStorage.getItem(CREDENTIALS_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<Credentials> | null
    if (parsed && typeof parsed.projectId === 'string' && typeof parsed.token === 'string') {
      return { projectId: parsed.projectId, token: parsed.token }
    }
    return null
  } catch {
    return null
  }
}

export function saveCredentials(credentials: Credentials) {
  window.sessionStorage.setItem(CREDENTIALS_KEY, JSON.stringify(credentials))
}

export function clearCredentials() {
  window.sessionStorage.removeItem(CREDENTIALS_KEY)
}

function extractValidationErrors(rawErrors: unknown): ValidationDetail[] {
  if (!Array.isArray(rawErrors)) return []
  return rawErrors.map((item) => {
    if (!item || typeof item !== 'object') return { path: 'request', message: String(item) }
    const record = item as { loc?: unknown[]; msg?: unknown; message?: unknown; path?: unknown }
    const path = Array.isArray(record.loc)
      ? record.loc.map((segment) => String(segment)).join('.')
      : typeof record.path === 'string'
        ? record.path
        : 'request'
    const message =
      typeof record.msg === 'string'
        ? record.msg
        : typeof record.message === 'string'
          ? record.message
          : JSON.stringify(item)
    return { path, message }
  })
}

export function classifyErrorCategory(status: number, code: string): ErrorCategory {
  if (status === 401 || status === 403 || code === 'unauthorized' || code === 'forbidden') return 'unauthorized'
  if (status === 503 || code === 'compiler_unconfigured' || code === 'retrieval_unconfigured') {
    return 'provider_unavailable'
  }
  if (code === 'approval_required') return 'approval_required'
  if (status === 422) return 'validation'
  if (status === 409) return 'conflict'
  if (status === 404) return 'not_found'
  if (status === 413) return 'too_large'
  return 'failure'
}

export function parseApiError(body: unknown, status: number): ApiError {
  const parsed: ApiErrorBody = body && typeof body === 'object' ? (body as ApiErrorBody) : {}
  const detail = parsed.detail && typeof parsed.detail === 'object' ? parsed.detail : undefined
  const code = detail?.code || parsed.code || `http_${status}`
  const message =
    (typeof parsed.detail === 'string' ? parsed.detail : detail?.message || parsed.message) ||
    (status >= 500
      ? `The server is not responding correctly (${status}). Try again in a moment.`
      : `The request was refused (${status}).`)
  return new ApiError(message, {
    status,
    code,
    category: classifyErrorCategory(status, code),
    validationErrors: extractValidationErrors(detail?.errors ?? parsed.errors),
  })
}

export async function apiJson<T>(path: string, credentials: Credentials, init: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${import.meta.env.VITE_API_BASE_URL || ''}${path}`, {
      ...init,
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${credentials.token}`,
        'X-Project-ID': credentials.projectId,
        ...(init.headers || {}),
      },
    })
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') throw cause
    throw new ApiError('Could not reach the server. Check that WorkflowCapture is running and try again.', {
      status: 0,
      code: 'network_error',
      category: 'network',
    })
  }

  let body: unknown
  let readable = true
  try {
    body = await response.json()
  } catch {
    readable = false
  }
  if (!response.ok) throw parseApiError(body, response.status)
  if (!readable || !body || typeof body !== 'object') {
    throw new ApiError('The server sent a response this application cannot read.', {
      status: response.status,
      code: 'unexpected_response',
    })
  }
  return body as T
}

/** Fetch a `{ items: [...] }` collection, rejecting any other shape. */
export async function apiList<T>(path: string, credentials: Credentials, init: RequestInit = {}): Promise<T[]> {
  const body = await apiJson<{ items?: unknown }>(path, credentials, init)
  if (!Array.isArray(body.items)) {
    throw new ApiError('The server sent a response this application cannot read.', {
      status: 200,
      code: 'unexpected_response',
    })
  }
  return body.items as T[]
}

export type ErrorInfo = {
  message: string
  category: ErrorCategory
  code: string
  validationErrors: ValidationDetail[]
}

export function errorInfo(cause: unknown, fallback = 'Something went wrong. Try again.'): ErrorInfo {
  if (cause instanceof ApiError) {
    return {
      message: cause.message,
      category: cause.category,
      code: cause.code,
      validationErrors: cause.validationErrors,
    }
  }
  return {
    message: cause instanceof Error && cause.message ? cause.message : fallback,
    category: 'failure',
    code: 'client_error',
    validationErrors: [],
  }
}
