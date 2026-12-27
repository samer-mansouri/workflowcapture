/** @vitest-environment jsdom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ExecutionList } from './ExecutionList'
import type { Credentials, Execution } from '../types'

const credentials: Credentials = { projectId: 'p1', token: 'secret-token' }

const executionItem: Execution = {
  id: 'exec-42',
  workflow_id: 'update-company',
  workflow_version: 2,
  status: 'failed',
  inputs: { company_name: 'Acme' },
  outputs: {},
  error: 'selector failed',
  approved: true,
  created_at: '2026-12-27T10:17:00Z',
  finished_at: '2026-12-27T10:17:10Z',
  events: [
    {
      id: 'ev-1',
      seq: 1,
      event_type: 'recovery',
      action_id: 'fill_email',
      kind: 'fill',
      status: 'proposed',
      error: null,
      detail: {
        failed_selector: { kind: 'css', value: '#old-email' },
        repaired_selectors: [{ kind: 'css', value: '#email' }],
        evidence_refs: ['event 14'],
      },
      created_at: '2026-12-27T10:17:05Z',
    },
  ],
}

let root: Root | undefined
let container: HTMLDivElement | undefined

beforeEach(() => {
  ;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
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
    for (let i = 0; i < 6; i += 1) await Promise.resolve()
  })
}

describe('ExecutionList', () => {
  it('filters executions and opens full detail on inspect', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/v1/executions/exec-42') {
        return { ok: true, status: 200, json: async () => executionItem } as Response
      }
      return { ok: true, status: 200, json: async () => ({ items: [executionItem] }) } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    const onSelect = vi.fn()

    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root?.render(<ExecutionList credentials={credentials} onSelect={onSelect} />))
    await flush()

    expect(container.textContent).toContain('exec-42')
    expect(container.textContent).toContain('update-company')

    const statusSelect = container.querySelector('select') as HTMLSelectElement
    act(() => {
      statusSelect.value = 'failed'
      statusSelect.dispatchEvent(new Event('change', { bubbles: true }))
    })
    act(() => {
      container?.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    await flush()

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/v1/executions?status=failed'),
      expect.anything(),
    )

    const inspectBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Inspect'),
    )
    act(() => inspectBtn?.click())
    await flush()

    expect(onSelect).toHaveBeenCalledWith(executionItem)
  })

  it('shows unauthorized state on 401', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: false,
      status: 401,
      json: async () => ({ detail: { code: 'unauthorized', message: 'Bearer authentication required' } }),
    }) as Response)
    vi.stubGlobal('fetch', fetchMock)

    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() =>
      root?.render(<ExecutionList credentials={credentials} onSelect={vi.fn()} onUnauthorized={vi.fn()} />),
    )
    await flush()

    expect(container.textContent).toContain('Authentication required')
    expect(container.textContent).toContain('Bearer authentication required')
  })
})
