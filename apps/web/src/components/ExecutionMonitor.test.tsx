/** @vitest-environment jsdom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ExecutionMonitor, isTerminalStatus } from './ExecutionMonitor'
import type { Credentials, Execution } from '../types'

const credentials: Credentials = { projectId: 'p1', token: 'secret-token' }

function makeExecution(status: string): Execution {
  return {
    id: 'exec-1',
    workflow_id: 'demo',
    workflow_version: 1,
    status,
    inputs: {},
    outputs: {},
    error: null,
    created_at: '2026-01-02T10:00:00Z',
    finished_at: status === 'queued' ? null : '2026-01-02T10:01:00Z',
  }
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
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function flush() {
  await act(async () => {
    for (let index = 0; index < 6; index += 1) await Promise.resolve()
  })
}

function renderMonitor(initial: Execution) {
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() =>
    root?.render(<ExecutionMonitor credentials={credentials} initial={initial} onBack={vi.fn()} />),
  )
}

describe('ExecutionMonitor', () => {
  it('treats uncertain as a terminal status with an explanation', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    renderMonitor(makeExecution('uncertain'))
    await flush()

    expect(isTerminalStatus('uncertain')).toBe(true)
    expect(container?.querySelector('.status-pill')?.textContent).toBe('uncertain')
    expect(container?.textContent).toContain('Execution outcome uncertain')
    expect(container?.textContent).toContain('not being retried')
    expect(container?.textContent).toContain('check the target system')
    expect(container?.textContent).not.toContain('Execution in progress')
    expect(container?.textContent).not.toContain('Refreshing from the API…')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('stops polling once a queued execution becomes uncertain', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(async () =>
      Promise.resolve({ ok: true, status: 200, json: async () => makeExecution('uncertain') } as Response),
    )
    vi.stubGlobal('fetch', fetchMock)

    renderMonitor(makeExecution('queued'))
    await flush()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500)
    })
    await flush()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(container?.textContent).toContain('Execution outcome uncertain')
    expect(container?.textContent).toContain('not being retried')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4500)
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})
