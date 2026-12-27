/** @vitest-environment jsdom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AuditLog } from './AuditLog'
import type { Credentials } from '../types'

const credentials: Credentials = { projectId: 'p1', token: 'secret-token' }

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

describe('AuditLog', () => {
  it('renders audit events and handles empty state', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          items: [
            {
              id: 'aud-1',
              actor: 'api-key',
              action: 'recording.created',
              resource_type: 'workflow',
              resource_id: 'update-company',
              detail: { version: 1 },
              created_at: '2026-12-27T10:16:00Z',
            },
          ],
        }),
      } as Response)
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ items: [] }),
      } as Response)
    vi.stubGlobal('fetch', fetchMock)

    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root?.render(<AuditLog credentials={credentials} />))
    await flush()

    expect(container.textContent).toContain('recording.created')
    expect(container.textContent).toContain('update-company')

    const refreshBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Refresh'),
    )
    act(() => refreshBtn?.click())
    await flush()

    expect(container.textContent).toContain('No audit events yet')
  })
})
