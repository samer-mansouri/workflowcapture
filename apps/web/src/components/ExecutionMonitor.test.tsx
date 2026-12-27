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

  it('renders event timeline and recovery event details with failed selector, repair, and cited evidence', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    const withEvents: Execution = {
      ...makeExecution('failed'),
      error: 'action fill_email failed',
      events: [
        {
          id: 'e1',
          seq: 1,
          event_type: 'execution',
          action_id: null,
          kind: null,
          status: 'running',
          error: null,
          detail: { worker_id: 'w1' },
          created_at: '2026-01-02T10:00:01Z',
        },
        {
          id: 'e2',
          seq: 2,
          event_type: 'action',
          action_id: 'fill_email',
          kind: 'fill',
          status: 'failed',
          error: 'selector matched 0 elements',
          detail: null,
          created_at: '2026-01-02T10:00:02Z',
        },
        {
          id: 'e3',
          seq: 3,
          event_type: 'recovery',
          action_id: 'fill_email',
          kind: 'fill',
          status: 'proposed',
          error: null,
          detail: {
            failed_selector: { kind: 'css', value: '#old-email' },
            repaired_selectors: [{ kind: 'label', value: 'Email' }],
            rationale: 'Matched recorded label selector from persisted evidence',
            evidence_refs: ['rev1:fill_email', 'event 14'],
          },
          created_at: '2026-01-02T10:00:03Z',
        },
      ],
    }

    renderMonitor(withEvents)
    await flush()

    expect(container?.textContent).toContain('Event timeline')
    expect(container?.textContent).toContain('selector matched 0 elements')
    expect(container?.textContent).toContain('Failed selector:')
    expect(container?.textContent).toContain('css: #old-email')
    expect(container?.textContent).toContain('Repair proposal:')
    expect(container?.textContent).toContain('label: Email')
    expect(container?.textContent).toContain('Cited evidence:')
    expect(container?.textContent).toContain('rev1:fill_email')
    expect(container?.textContent).toContain('event 14')
  })
})
