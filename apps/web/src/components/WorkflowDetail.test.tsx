/** @vitest-environment jsdom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { WorkflowDetail } from './WorkflowDetail'
import type { Credentials, Execution, Workflow } from '../types'

const credentials: Credentials = { projectId: 'p1', token: 'secret-token' }

function makeWorkflow(risk: 'read' | 'write'): Workflow {
  return {
    id: 'demo',
    version: 1,
    created_at: '2026-01-02T10:00:00Z',
    definition: {
      version: '1',
      id: 'demo',
      name: risk === 'write' ? 'Write workflow' : 'Read workflow',
      objective: 'Test workflow',
      risk,
      review_required: risk === 'write',
      actions: [{ id: 'go', kind: 'navigate', url: 'https://example.test' }],
    },
  }
}

const queuedExecution: Execution = {
  id: 'exec-1',
  workflow_id: 'demo',
  workflow_version: 1,
  status: 'queued',
  inputs: {},
  outputs: {},
  error: null,
  created_at: '2026-01-02T10:00:00Z',
  finished_at: null,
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
    for (let index = 0; index < 6; index += 1) await Promise.resolve()
  })
}

function jsonResponse(body: unknown, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response)
}

function findButton(label: string) {
  const button = Array.from(container?.querySelectorAll('button') ?? []).find((item) =>
    item.textContent?.includes(label),
  )
  if (!button) throw new Error(`Button not found: ${label}`)
  return button
}

async function renderDetail(workflow: Workflow) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).includes('/executions')) return jsonResponse(queuedExecution, 202)
    return jsonResponse(workflow)
  })
  vi.stubGlobal('fetch', fetchMock)
  const onExecution = vi.fn()
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() =>
    root?.render(
      <WorkflowDetail
        workflow={workflow}
        credentials={credentials}
        onBack={vi.fn()}
        onSaved={vi.fn()}
        onExecution={onExecution}
      />,
    ),
  )
  await flush()
  return { fetchMock, onExecution }
}

function postCalls(fetchMock: ReturnType<typeof vi.fn>) {
  return fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'POST')
}

describe('WorkflowDetail approval', () => {
  it('requires explicit confirmation before sending approved=true for write workflows', async () => {
    const { fetchMock, onExecution } = await renderDetail(makeWorkflow('write'))

    act(() => findButton('Run workflow').click())
    await flush()

    expect(postCalls(fetchMock)).toHaveLength(0)
    const dialog = container?.querySelector('[role="alertdialog"]')
    expect(dialog?.textContent).toContain('Confirm write workflow')
    expect(dialog?.textContent).toContain('write')

    act(() => findButton('Approve and run').click())
    await flush()

    const posts = postCalls(fetchMock)
    expect(posts).toHaveLength(1)
    const body = JSON.parse(String((posts[0][1] as RequestInit).body))
    expect(body.approved).toBe(true)
    expect(onExecution).toHaveBeenCalledWith(queuedExecution)
  })

  it('runs read workflows without approval or a confirmation prompt', async () => {
    const { fetchMock } = await renderDetail(makeWorkflow('read'))

    act(() => findButton('Run workflow').click())
    await flush()

    expect(container?.querySelector('[role="alertdialog"]')).toBeNull()
    const posts = postCalls(fetchMock)
    expect(posts).toHaveLength(1)
    const body = JSON.parse(String((posts[0][1] as RequestInit).body))
    expect(body.approved).toBe(false)
  })

  it('requires explicit confirmation when review_required is true even on read risk', async () => {
    const reviewRead = makeWorkflow('read')
    reviewRead.definition.review_required = true
    const { fetchMock } = await renderDetail(reviewRead)

    act(() => findButton('Run workflow').click())
    await flush()

    expect(postCalls(fetchMock)).toHaveLength(0)
    expect(container?.querySelector('[role="alertdialog"]')).not.toBeNull()

    act(() => findButton('Approve and run').click())
    await flush()

    const posts = postCalls(fetchMock)
    expect(posts).toHaveLength(1)
    const body = JSON.parse(String((posts[0][1] as RequestInit).body))
    expect(body.approved).toBe(true)
  })

  it('lists versions, compares two versions, and shows server 422 validation errors on save', async () => {
    const v1: Workflow = {
      id: 'demo',
      version: 1,
      created_at: '2026-01-01T10:00:00Z',
      definition: {
        version: '1',
        id: 'demo',
        name: 'Demo v1',
        objective: 'First objective',
        risk: 'read',
        review_required: false,
        parameters: { query: { type: 'string', required: true } },
        actions: [{ id: 'go', kind: 'navigate', url: 'https://example.test' }],
      },
    }
    const v2: Workflow = {
      id: 'demo',
      version: 2,
      created_at: '2026-01-02T10:00:00Z',
      definition: {
        version: '1',
        id: 'demo',
        name: 'Demo v2',
        objective: 'Updated objective',
        risk: 'write',
        review_required: true,
        parameters: {
          query: { type: 'string', required: true },
          limit: { type: 'integer', required: false, default: 5 },
        },
        actions: [
          { id: 'go', kind: 'navigate', url: 'https://example.test' },
          { id: 'save_btn', kind: 'click', selectors: [{ kind: 'role', role: 'button', value: 'Save' }] },
        ],
      },
    }

    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/v1/workflows/demo/versions' && (!init?.method || init.method === 'GET')) {
        return jsonResponse({ items: [v1, v2] })
      }
      if (url === '/v1/workflows/demo/versions' && init?.method === 'POST') {
        return jsonResponse(
          {
            detail: {
              code: 'workflow_invalid',
              message: 'workflow failed schema validation',
              errors: [{ loc: ['workflow', 'name'], msg: 'Field required' }],
            },
          },
          422,
        )
      }
      return jsonResponse(v2)
    })
    vi.stubGlobal('fetch', fetchMock)

    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() =>
      root?.render(
        <WorkflowDetail
          workflow={v2}
          credentials={credentials}
          onBack={vi.fn()}
          onSaved={vi.fn()}
          onExecution={vi.fn()}
        />,
      ),
    )
    await flush()

    act(() => findButton('Compare versions (2)').click())
    await flush()

    expect(container.textContent).toContain('Demo v1')
    expect(container.textContent).toContain('Demo v2')
    expect(container.textContent).toContain('save_btn')
    expect(container.textContent).toContain('added')

    act(() => findButton('Save new version').click())
    await flush()

    expect(container.textContent).toContain('workflow failed schema validation')
    expect(container.textContent).toContain('workflow.name')
  })

  it('masks sensitive parameters in the run form', async () => {
    const workflow = makeWorkflow('read')
    workflow.definition.parameters = {
      account_password: { type: 'string', required: true },
      shipping: { type: 'string', required: true },
    }
    vi.stubGlobal('fetch', vi.fn(() => jsonResponse([workflow])))
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() =>
      root?.render(
        <WorkflowDetail
          workflow={workflow}
          credentials={credentials}
          onBack={() => undefined}
          onSaved={() => undefined}
          onExecution={() => undefined}
        />,
      ),
    )
    await flush()

    const inputs = Object.fromEntries(
      Array.from(container.querySelectorAll('label.parameter-input')).map((label) => [
        label.querySelector('code')?.textContent,
        label.querySelector('input')?.type,
      ]),
    )
    expect(inputs).toMatchObject({ account_password: 'password', shipping: 'text' })
  })
})
