/** @vitest-environment jsdom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { WorkflowList } from './App'

const props = {
  workflows: [],
  onRetry: vi.fn(),
  onSelect: vi.fn(),
  onRecord: vi.fn(),
}

let root: Root
let container: HTMLDivElement

beforeEach(() => {
  ;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
})

afterEach(() => {
  act(() => root?.unmount())
  container?.remove()
})

describe('WorkflowList', () => {
  function renderList(overrides: { loading: boolean; error: string | null }) {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root.render(<WorkflowList {...props} {...overrides} />))
  }

  it('shows a loading state while workflows are being fetched', () => {
    renderList({ loading: true, error: null })

    expect(container.textContent).toContain('Loading workflows…')
  })

  it('shows the API error and retry action when loading fails', () => {
    renderList({ loading: false, error: 'API unavailable' })

    expect(container.querySelector('h2')?.textContent).toBe('Couldn’t load workflows')
    expect(container.querySelector('.empty p')?.textContent).toContain('API unavailable')
    expect(container.querySelector('button.secondary')?.textContent).toBe('Try again')
  })
})
