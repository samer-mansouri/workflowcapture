import type { Credentials } from './types'

export const CREDENTIALS_KEY = 'workflowcapture.credentials'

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

export function apiMessage(body: { detail?: { message?: string } | string; message?: string }, status: number) {
  return (
    (typeof body.detail === 'string' ? body.detail : body.detail?.message || body.message) ||
    `Request failed (${status})`
  )
}

export function formatDate(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.valueOf())
    ? value
    : date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}
