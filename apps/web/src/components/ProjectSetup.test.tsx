/** @vitest-environment jsdom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ProjectSetup } from './ProjectSetup'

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

describe('ProjectSetup', () => {
  it('connects when credentials succeed and shows unauthorized error on 401/403', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 403,
        json: async () => ({ detail: { code: 'forbidden', message: 'project access denied' } }),
      } as Response)
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ items: [] }),
      } as Response)
    vi.stubGlobal('fetch', fetchMock)

    const onConnect = vi.fn()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root?.render(<ProjectSetup onConnect={onConnect} />))

    const inputs = container.querySelectorAll('input')
    act(() => {
      setInputValue(inputs[0], 'p1')
      setInputValue(inputs[1], 'bad-token')
    })

    act(() => {
      container?.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    await flush()

    expect(container.textContent).toContain('Authentication required')
    expect(container.textContent).toContain('project access denied')
    expect(onConnect).not.toHaveBeenCalled()

    act(() => {
      setInputValue(inputs[1], 'good-token')
    })
    act(() => {
      container?.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    await flush()

    expect(onConnect).toHaveBeenCalledWith({ projectId: 'p1', token: 'good-token' })
  })
})
