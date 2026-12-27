/** @vitest-environment jsdom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CapabilitySearch } from './CapabilitySearch'
import type { CapabilitySearchResponse, Credentials } from '../types'

const credentials: Credentials = { projectId: 'p1', token: 'secret-token' }

const searchResult: CapabilitySearchResponse = {
  query: 'update company email',
  limit: 5,
  origin: null,
  items: [
    {
      key: 'rev1:fill_email',
      action: 'fill_email',
      description: 'Fill company email input',
      origin: 'http://127.0.0.1:18681',
      project: 'p1',
      depth: 1,
      score: 0.84,
      vector_score: 0.79,
      provenance: {
        seed_keys: ['rev1:fill_email'],
        prerequisites: ['fill_phone'],
        references: ['event 14'],
        selectors: [{ kind: 'css', value: '#email', role: null }],
      },
    },
  ],
  vector_baseline: [
    {
      id: 'vec-1',
      score: 0.79,
      payload: {
        key: 'rev1:fill_email',
        origin: 'http://127.0.0.1:18681',
        description: 'Fill company email input',
        model: 'text-embedding-3-small',
      },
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

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
  setter?.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

describe('CapabilitySearch', () => {
  it('displays graph results with depth and provenance beside vector baseline', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => searchResult,
    }) as Response)
    vi.stubGlobal('fetch', fetchMock)

    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root?.render(<CapabilitySearch credentials={credentials} />))
    await flush()

    expect(container.textContent).toContain('Search indexed capabilities')

    const queryInput = container.querySelector('input') as HTMLInputElement
    act(() => setInputValue(queryInput, 'update company email'))
    act(() => {
      container?.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    await flush()

    expect(container.textContent).toContain('Graph results')
    expect(container.textContent).toContain('Vector baseline')
    expect(container.textContent).toContain('depth 1')
    expect(container.textContent).toContain('fill_phone')
    expect(container.textContent).toContain('event 14')
    expect(container.textContent).toContain('#email')
    expect(container.textContent).toContain('text-embedding-3-small')
  })

  it('shows provider unavailable when knowledge service returns 503', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: false,
      status: 503,
      json: async () => ({ detail: { code: 'retrieval_unconfigured', message: 'Knowledge service unconfigured' } }),
    }) as Response)
    vi.stubGlobal('fetch', fetchMock)

    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root?.render(<CapabilitySearch credentials={credentials} />))

    const queryInput = container.querySelector('input') as HTMLInputElement
    act(() => setInputValue(queryInput, 'email'))
    act(() => {
      container?.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    await flush()

    expect(container.textContent).toContain('Provider unavailable')
    expect(container.textContent).toContain('Knowledge service unconfigured')
  })
})
