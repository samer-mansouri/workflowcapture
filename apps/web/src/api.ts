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
  | 'conflict'
  | 'not_found'
  | 'too_large'
  | 'failure'

type ApiErrorBody = {
  code?: string
  message?: string
  errors?: unknown[]
  detail?:
    | string
    | {
        code?: string
        message?: string
        errors?: unknown[]
      }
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

export async function api(path: string, credentials: Credentials, init: RequestInit = {}) {
  return fetch(`${import.meta.env.VITE_API_BASE_URL || ''}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${credentials.token}`,
      'X-Project-ID': credentials.projectId,
      ...(init.headers || {}),
    },
  })
}

export function apiMessage(body: ApiErrorBody, status: number) {
  return (
    (typeof body.detail === 'string' ? body.detail : body.detail?.message || body.message) ||
    `Request failed (${status})`
  )
}

function extractValidationErrors(rawErrors: unknown): ValidationDetail[] {
  if (!Array.isArray(rawErrors)) return []
  return rawErrors.map((item) => {
    if (!item || typeof item !== 'object') {
      return { path: 'request', message: String(item) }
    }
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
  if (status === 401 || status === 403 || code === 'unauthorized' || code === 'forbidden') {
    return 'unauthorized'
  }
  if (
    status === 503 ||
    code === 'compiler_unconfigured' ||
    code === 'retrieval_unconfigured'
  ) {
    return 'provider_unavailable'
  }
  if (status === 422) return 'validation'
  if (status === 409) return 'conflict'
  if (status === 404) return 'not_found'
  if (status === 413 || code === 'recording_too_large' || code === 'payload_too_large') return 'too_large'
  return 'failure'
}

export function parseApiError(body: unknown, status: number): ApiError {
  const obj: ApiErrorBody = body && typeof body === 'object' ? (body as ApiErrorBody) : {}
  const detailObj = obj.detail && typeof obj.detail === 'object' ? obj.detail : undefined
  const code = detailObj?.code || obj.code || `http_${status}`
  const message = apiMessage(obj, status)
  const validationErrors = extractValidationErrors(detailObj?.errors ?? obj.errors)
  return new ApiError(message, {
    status,
    code,
    category: classifyErrorCategory(status, code),
    validationErrors,
  })
}

export async function apiJson<T>(path: string, credentials: Credentials, init: RequestInit = {}): Promise<T> {
  const response = await api(path, credentials, init)
  let body: unknown = {}
  try {
    body = await response.json()
  } catch {
    body = {}
  }
  if (!response.ok) {
    throw parseApiError(body, response.status)
  }
  return body as T
}

export function errorInfo(cause: unknown, fallback = 'Request failed'): {
  message: string
  category: ErrorCategory
  code: string
  validationErrors: ValidationDetail[]
} {
  if (cause instanceof ApiError) {
    return {
      message: cause.message,
      category: cause.category,
      code: cause.code,
      validationErrors: cause.validationErrors,
    }
  }
  if (cause instanceof Error) {
    return {
      message: cause.message,
      category: 'failure',
      code: 'client_error',
      validationErrors: [],
    }
  }
  return {
    message: fallback,
    category: 'failure',
    code: 'unknown_error',
    validationErrors: [],
  }
}

export function formatDate(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.valueOf())
    ? value
    : date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

export function formatDateTime(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.valueOf())
    ? value
    : date.toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      })
}
