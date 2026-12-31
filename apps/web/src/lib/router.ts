import { useSyncExternalStore } from 'react'

/**
 * A small History API router. Every page has a URL, so refresh, back and links work.
 * nginx and the Vite dev server both serve index.html for unknown paths.
 */
type Location = { path: string; query: URLSearchParams }

const listeners = new Set<() => void>()
let blocker: ((proceed: () => void) => void) | null = null
let currentHref = typeof window === 'undefined' ? '/' : window.location.pathname + window.location.search
let snapshot = read()
let moved = false

function read(): Location {
  if (typeof window === 'undefined') return { path: '/', query: new URLSearchParams() }
  return { path: window.location.pathname, query: new URLSearchParams(window.location.search) }
}

function notify() {
  moved = true
  currentHref = window.location.pathname + window.location.search
  snapshot = read()
  listeners.forEach((listener) => listener())
}

if (typeof window !== 'undefined') {
  window.addEventListener('popstate', () => {
    const target = window.location.pathname + window.location.search
    if (blocker && target !== currentHref) {
      const guard = blocker
      // The browser has already moved; restore the page being guarded and ask first.
      window.history.pushState(null, '', currentHref)
      guard(() => navigate(target, { force: true }))
      return
    }
    notify()
  })
}

export function navigate(href: string, options: { replace?: boolean; force?: boolean } = {}) {
  if (href === currentHref && !options.replace) return
  if (blocker && !options.force) {
    blocker(() => navigate(href, { ...options, force: true }))
    return
  }
  if (options.force) blocker = null
  window.history[options.replace ? 'replaceState' : 'pushState'](null, '', href)
  notify()
}

/** Ask before leaving the page. The guard receives a function that continues the navigation. */
export function setNavigationGuard(guard: ((proceed: () => void) => void) | null) {
  blocker = guard
}

/** Whether the person has changed page since the application loaded. */
export const hasNavigated = () => moved

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useLocation(): Location {
  return useSyncExternalStore(subscribe, () => snapshot)
}

/** Match `/workflows/:id/run` style patterns. Returns decoded parameters, or null. */
export function matchPath(pattern: string, path: string): Record<string, string> | null {
  const expected = pattern.split('/').filter(Boolean)
  const actual = path.split('/').filter(Boolean)
  if (expected.length !== actual.length) return null
  const params: Record<string, string> = {}
  for (let index = 0; index < expected.length; index += 1) {
    if (expected[index].startsWith(':')) {
      try {
        params[expected[index].slice(1)] = decodeURIComponent(actual[index])
      } catch {
        return null
      }
    } else if (expected[index] !== actual[index]) {
      return null
    }
  }
  return params
}

function withQuery(path: string, query: Record<string, string | number | null | undefined> = {}) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== null && value !== undefined && value !== '') params.set(key, String(value))
  }
  const text = params.toString()
  return text ? `${path}?${text}` : path
}

export type WorkflowTab = 'steps' | 'run' | 'runs' | 'versions' | 'edit'

export const paths = {
  workflows: () => '/workflows',
  workflow: (id: string, tab: WorkflowTab = 'steps', query?: Record<string, string | number | null | undefined>) =>
    withQuery(`/workflows/${encodeURIComponent(id)}${tab === 'steps' ? '' : `/${tab}`}`, query),
  runs: (query?: Record<string, string | number | null | undefined>) => withQuery('/runs', query),
  run: (id: string) => `/runs/${encodeURIComponent(id)}`,
  compareRuns: (first: string, second: string) => withQuery('/runs/compare', { first, second }),
  recordings: () => '/recordings',
  importRecording: () => '/recordings/import',
  recording: (id: string) => `/recordings/${encodeURIComponent(id)}`,
  search: () => '/search',
  audit: () => '/audit',
  settings: () => '/settings',
}
