/** @vitest-environment jsdom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Recording } from './Recording'
import type { CompileResponse, Credentials, RawRecording, Workflow } from '../types'

const credentials: Credentials = { projectId: 'p1', token: 'secret-token' }

const rawRecording: RawRecording = {
  id: 'raw-1',
  recording_id: 'ext-rec-1',
  version: '1',
  name: 'Update company',
  event_count: 2,
  size_bytes: 512,
  created_at: '2026-12-27T10:15:00Z',
  recording: {
    version: '1',
    id: 'ext-rec-1',
    events: [
      {
        kind: 'navigate',
        url: 'http://127.0.0.1:18681/societe/list.php',
        timestamp: 1000,
        context: { navigation_source: 'native' },
      },
      {
        kind: 'fill',
        url: 'http://127.0.0.1:18681/societe/list.php',
        timestamp: 1001,
        selectors: [{ kind: 'css', value: '#password' }],
      },
    ],
  },
}

const compileResult: CompileResponse = {
  recording_id: 'raw-1',
  status: 'draft',
  model: 'gpt-4o-mini',
  compiled_at: '2026-12-27T10:15:10Z',
  usage: { prompt_tokens: 1200, completion_tokens: 450, total_tokens: 1650 },
  warnings: ['Verify target selector'],
  decisions: [{ action_id: 'open_list', explanation: 'Navigated to list page', evidence: ['event 1'] }],
  parameters: { company_name: { type: 'string', required: true, min_length: 1 } },
  definition: {
    version: '1',
    id: 'update-company',
    name: 'Update company',
    objective: 'Open company list',
    risk: 'read',
    review_required: false,
    parameters: { company_name: { type: 'string', required: true, min_length: 1 } },
    outputs: [],
    actions: [
      {
        id: 'open_list',
        kind: 'navigate',
        url: 'http://127.0.0.1:18681/societe/list.php',
      },
    ],
  },
}

const savedWorkflow: Workflow = {
  id: 'update-company',
  version: 1,
  created_at: '2026-12-27T10:16:00Z',
  definition: compileResult.definition,
  knowledge: { status: 'indexed', revision: 'rev-1', error: null },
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
    for (let i = 0; i < 8; i += 1) await Promise.resolve()
  })
}

function jsonResponse(body: unknown, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response)
}

function setTextArea(el: HTMLTextAreaElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set
  setter?.call(el, value)
  el.dispatchEvent(new Event('input', { bubbles: true }))
}

function findButton(label: string) {
  const btn = Array.from(container?.querySelectorAll('button') ?? []).find((item) =>
    item.textContent?.includes(label),
  )
  if (!btn) throw new Error(`Button not found: ${label}`)
  return btn
}

describe('Recording lifecycle', () => {
  it('imports extension recording, previews redacted events, compiles with usage, handles 422 validation, and saves', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.startsWith('/v1/recordings/raw') && (!init?.method || init.method === 'GET')) {
        return jsonResponse({ items: [] })
      }
      if (url === '/v1/recordings/raw' && init?.method === 'POST') {
        return jsonResponse(rawRecording, 201)
      }
      if (url === '/v1/recordings/raw-1/compile' && init?.method === 'POST') {
        return jsonResponse(compileResult, 200)
      }
      if (url === '/v1/recordings' && init?.method === 'POST') {
        if (fetchMock.mock.calls.filter(([u]) => String(u) === '/v1/recordings').length === 1) {
          return jsonResponse(
            {
              detail: {
                code: 'workflow_invalid',
                message: 'workflow failed schema validation',
                errors: [{ loc: ['workflow', 'actions', 0, 'url'], msg: 'invalid url' }],
              },
            },
            422,
          )
        }
        return jsonResponse(savedWorkflow, 201)
      }
      return jsonResponse({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    const onSaved = vi.fn()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root?.render(<Recording credentials={credentials} onSaved={onSaved} />))
    await flush()

    expect(container.textContent).toContain('No raw recordings yet')

    const textarea = container.querySelector('textarea') as HTMLTextAreaElement
    act(() => {
      setTextArea(
        textarea,
        JSON.stringify({
          version: '1',
          id: 'ext-rec-1',
          events: rawRecording.recording.events,
        }),
      )
    })
    act(() => {
      container?.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    await flush()

    // The pasted original can contain secrets, so it must not stay on screen after import.
    expect((container.querySelector('textarea') as HTMLTextAreaElement).value).toBe('')

    expect(container.textContent).toContain('Redacted event preview')
    expect(container.textContent).toContain('Redacted / empty')

    act(() => findButton('Compile to draft').click())
    await flush()

    expect(container.textContent).toContain('gpt-4o-mini')
    expect(container.textContent).toContain('Prompt: 1200')
    expect(container.textContent).toContain('Total: 1650')
    expect(container.textContent).toContain('Verify target selector')
    expect(container.textContent).toContain('Navigated to list page')

    act(() => findButton('Save validated workflow').click())
    await flush()

    expect(container.textContent).toContain('workflow failed schema validation')
    expect(container.textContent).toContain('workflow.actions.0.url')

    act(() => findButton('Save validated workflow').click())
    await flush()

    expect(container.textContent).toContain('Knowledge index: indexed')
    expect(onSaved).toHaveBeenCalledWith(savedWorkflow)
  })

  it('shows provider unavailable state when compiler returns 503', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.startsWith('/v1/recordings/raw?') && (!init?.method || init.method === 'GET')) {
        return jsonResponse({ items: [rawRecording] })
      }
      if (url === '/v1/recordings/raw/raw-1') {
        return jsonResponse(rawRecording)
      }
      if (url === '/v1/recordings/raw-1/compile') {
        return jsonResponse(
          { detail: { code: 'compiler_unconfigured', message: 'OPENAI_API_KEY is missing' } },
          503,
        )
      }
      return jsonResponse({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root?.render(<Recording credentials={credentials} onSaved={vi.fn()} />))
    await flush()

    act(() => findButton('Update company').click())
    await flush()

    act(() => findButton('Compile to draft').click())
    await flush()

    expect(container.textContent).toContain('Provider unavailable')
    expect(container.textContent).toContain('OPENAI_API_KEY is missing')
  })
})
