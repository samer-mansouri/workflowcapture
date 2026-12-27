/** @vitest-environment jsdom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App, { WorkflowList } from './App'
import { CREDENTIALS_KEY, clearCredentials, loadCredentials, saveCredentials } from './api'
import type { Workflow } from './types'

const workflow: Workflow = {
  id: 'demo',
  version: 1,
  created_at: '2026-01-02T10:00:00Z',
  definition: {
    version: '1',
    id: 'demo',
    name: 'Demo workflow',
    objective: 'Read a demo page',
    risk: 'read',
    review_required: false,
    actions: [{ id: 'go', kind: 'navigate', url: 'https://example.test' }],
  },
}

const props: {
  workflows: Workflow[]
  loading: boolean
  error: string | null
  onRetry: () => void
  onSelect: (workflow: Workflow) => void
  onRecord: () => void
} = {
  workflows: [],
  loading: false,
  error: null,
  onRetry: vi.fn(),
  onSelect: vi.fn(),
  onRecord: vi.fn(),
}

let root: Root | undefined
let container: HTMLDivElement | undefined

beforeEach(() => {
  ;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  window.sessionStorage.clear()
  window.localStorage.clear()
})

afterEach(() => {
  if (root) act(() => root?.unmount())
  container?.remove()
  root = undefined
  container = undefined
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function flush() {
  await act(async () => {
    for (let index = 0; index < 6; index += 1) await Promise.resolve()
  })
}

describe('WorkflowList', () => {
  function renderList(overrides: Partial<typeof props>) {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root?.render(<WorkflowList {...props} {...overrides} />))
  }

  it('shows a loading state while workflows are being fetched', () => {
    renderList({ loading: true })

    expect(container?.textContent).toContain('Loading workflows…')
  })

  it('shows the API error and retry action when loading fails', () => {
    renderList({ error: 'API unavailable' })

    expect(container?.querySelector('h2')?.textContent).toBe('Couldn’t load workflows')
    expect(container?.querySelector('.empty p')?.textContent).toContain('API unavailable')
    expect(container?.querySelector('button.secondary')?.textContent).toBe('Try again')
  })

  it('shows an empty state when the project has no workflows', () => {
    renderList({ workflows: [] })

    expect(container?.querySelector('.empty h2')?.textContent).toBe('No workflows yet')
    expect(container?.textContent).toContain('Create a validated recording to add the first workflow')
    expect(container?.querySelector('.empty button.primary')?.textContent).toContain('New recording')
  })
})

describe('credentials storage', () => {
  it('stores credentials in sessionStorage instead of localStorage', () => {
    saveCredentials({ projectId: 'p1', token: 'secret-token' })

    expect(window.sessionStorage.getItem(CREDENTIALS_KEY)).toContain('p1')
    expect(window.localStorage.getItem(CREDENTIALS_KEY)).toBeNull()
    expect(loadCredentials()).toEqual({ projectId: 'p1', token: 'secret-token' })

    clearCredentials()
    expect(loadCredentials()).toBeNull()
  })

  it('ignores legacy localStorage credentials and loads from sessionStorage', async () => {
    const fetchMock = vi.fn(async () =>
      Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({ items: [workflow] }),
      } as Response),
    )
    vi.stubGlobal('fetch', fetchMock)
    window.localStorage.setItem(
      CREDENTIALS_KEY,
      JSON.stringify({ projectId: 'legacy', token: 'legacy-token' }),
    )
    window.sessionStorage.setItem(
      CREDENTIALS_KEY,
      JSON.stringify({ projectId: 'p1', token: 'session-token' }),
    )

    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root?.render(<App />))
    await flush()

    expect(fetchMock).toHaveBeenCalledWith(
      '/v1/workflows',
      expect.objectContaining({
        headers: expect.objectContaining({
          Authorization: 'Bearer session-token',
          'X-Project-ID': 'p1',
        }),
      }),
    )
    expect(container.textContent).toContain('Demo workflow')
    expect(container.textContent).not.toContain('legacy')
  })
})
