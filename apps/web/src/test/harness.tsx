import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, vi } from 'vitest'
import App from '../App'
import { CREDENTIALS_KEY } from '../lib/api'
import { navigate } from '../lib/router'
import type { Definition, Execution, ExecutionEvent, Workflow } from '../lib/types'

/** Renders the whole application at an address against a scripted API, as a person would use it. */

export type Call = { method: string; path: string; query: URLSearchParams; body: any; headers: Record<string, string> }
type Reply = { status?: number; body: unknown } | Error
type Handler = (call: Call, params: string[]) => Reply | Promise<Reply>

let root: Root | null = null
let routes: Array<{ method: string; pattern: RegExp; handler: Handler }> = []
export let calls: Call[] = []

export const page = () => document.body

beforeEach(() => {
  ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  sessionStorage.clear()
  localStorage.clear()
  routes = []
  calls = []
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo
  // jsdom has no modal dialogs.
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true
  }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false
  }
  vi.stubGlobal('fetch', async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://app.test')
    const call: Call = {
      method: init.method || 'GET',
      path: url.pathname,
      query: url.searchParams,
      body: init.body ? JSON.parse(String(init.body)) : undefined,
      headers: (init.headers || {}) as Record<string, string>,
    }
    calls.push(call)
    // Later routes win, so a test can override a default.
    for (const route of [...routes].reverse()) {
      const match = route.method === call.method && route.pattern.exec(call.path)
      if (!match) continue
      const reply = await route.handler(call, match.slice(1).map(decodeURIComponent))
      if (reply instanceof Error) throw reply
      return new Response(JSON.stringify(reply.body), { status: reply.status || 200 })
    }
    return new Response(JSON.stringify({ detail: { code: 'not_found', message: 'not found' } }), { status: 404 })
  })
})

afterEach(async () => {
  await act(async () => root?.unmount())
  root = null
  document.body.replaceChildren()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

/** `path` may contain `:name` parts, which are passed to the handler in order. */
export function on(method: string, path: string, reply: Reply | Handler) {
  const pattern = new RegExp(`^${path.replace(/:[a-z]+/g, '([^/]+)')}$`)
  routes.push({ method, pattern, handler: typeof reply === 'function' ? reply : () => reply })
}

export async function settle() {
  for (let round = 0; round < 4; round += 1) {
    await act(async () => {
      if (vi.isFakeTimers()) await vi.advanceTimersByTimeAsync(0)
      else await new Promise((resolve) => setTimeout(resolve, 0))
    })
  }
}

export async function open(address: string, options: { connected?: boolean } = {}) {
  if (options.connected !== false) {
    sessionStorage.setItem(CREDENTIALS_KEY, JSON.stringify({ projectId: 'demo', token: 'test-key' }))
  }
  navigate(address, { force: true, replace: true })
  const container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(<App />))
  await settle()
}

export function text(): string {
  return (page().textContent || '').replace(/\s+/g, ' ')
}

export function button(name: string | RegExp): HTMLElement {
  const matches = Array.from(page().querySelectorAll<HTMLElement>('button, a')).filter((element) => {
    const label = (element.getAttribute('aria-label') || element.textContent || '').trim()
    return typeof name === 'string' ? label === name : name.test(label)
  })
  if (!matches.length) throw new Error(`No button or link named ${name}. Page: ${text().slice(0, 600)}`)
  return matches[0]
}

export function has(name: string | RegExp): boolean {
  try {
    button(name)
    return true
  } catch {
    return false
  }
}

export async function click(target: string | RegExp | Element) {
  const element = target instanceof Element ? target : button(target)
  await act(async () => {
    ;(element as HTMLElement).click()
  })
  await settle()
}

export function field(label: string): HTMLInputElement {
  const match = Array.from(page().querySelectorAll('label')).find(
    (element) => (element.textContent || '').replace(' (optional)', '').trim() === label,
  )
  const control = match && document.getElementById(match.htmlFor)
  if (!control) throw new Error(`No field labelled ${label}`)
  return control as HTMLInputElement
}

export async function fill(label: string, value: string) {
  const control = field(label)
  const prototype =
    control instanceof HTMLSelectElement
      ? HTMLSelectElement.prototype
      : (control as unknown) instanceof HTMLTextAreaElement
        ? HTMLTextAreaElement.prototype
        : HTMLInputElement.prototype
  await act(async () => {
    Object.getOwnPropertyDescriptor(prototype, 'value')!.set!.call(control, value)
    control.dispatchEvent(new Event(control instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }))
  })
}

export const posts = () => calls.filter((call) => call.method === 'POST')
export const lastCall = () => calls[calls.length - 1]

/* Fixtures ----------------------------------------------------------------- */

export const customer: Definition = {
  version: '1',
  id: 'create-customer',
  name: 'Create customer',
  objective: 'Add a customer to the CRM',
  risk: 'write',
  review_required: true,
  // Stored alphabetically, used in a different order.
  parameters: {
    account_password: { type: 'string', required: true },
    customer_name: { type: 'string', required: true, min_length: 2 },
    shipping: { type: 'string', required: false },
  },
  actions: [
    { id: 'open', kind: 'navigate', url: 'https://crm.test/new' },
    { id: 'name', kind: 'fill', value: '${customer_name}', selectors: [{ kind: 'label', value: 'Name' }] },
    { id: 'password', kind: 'fill', value: '${account_password}', selectors: [{ kind: 'css', value: '#pw' }] },
    { id: 'save', kind: 'click', side_effect: true, selectors: [{ kind: 'role', role: 'button', value: 'Save' }] },
  ],
  postconditions: [{ kind: 'text_equals', value: '${customer_name}', selectors: [{ kind: 'css', value: 'h1' }] }],
}

export const report: Definition = {
  version: '1',
  id: 'read-report',
  name: 'Read report',
  objective: 'Read the total',
  risk: 'read',
  review_required: false,
  actions: [
    { id: 'open', kind: 'navigate', url: 'https://crm.test/report' },
    { id: 'total', kind: 'read_text', output: 'total', selectors: [{ kind: 'css', value: '#total' }] },
  ],
  outputs: ['total'],
}

export function saved(definition: Definition, version = 1): Workflow {
  return { id: definition.id, version, created_at: `2026-01-0${version}T10:00:00Z`, definition }
}

let sequence = 0
export function event(partial: Partial<ExecutionEvent>): ExecutionEvent {
  sequence += 1
  return {
    id: `event-${sequence}`,
    seq: sequence,
    event_type: 'action',
    status: 'succeeded',
    created_at: new Date(Date.UTC(2026, 0, 5, 10, 0, sequence)).toISOString(),
    ...partial,
  }
}

export function run(partial: Partial<Execution> = {}): Execution {
  return {
    id: 'run-1',
    workflow_id: 'create-customer',
    workflow_version: 1,
    status: 'queued',
    inputs: { customer_name: 'Harbor Lane', account_password: '[REDACTED]' },
    outputs: {},
    approved: true,
    approved_by: 'api-key:abc',
    approved_at: '2026-01-05T10:00:00Z',
    created_at: '2026-01-05T10:00:00Z',
    timeout_seconds: 300,
    events: [],
    ...partial,
  }
}

/** Serve these versions from every workflow endpoint. */
export function serveWorkflows(...versions: Workflow[]) {
  on('GET', '/v1/workflows', { body: { items: versions } })
  on('GET', '/v1/workflows/:id/versions', (_call, [id]) => {
    const items = versions.filter((item) => item.id === id)
    return items.length ? { body: { items } } : { status: 404, body: { detail: { code: 'not_found', message: 'workflow not found' } } }
  })
  on('GET', '/v1/workflows/:id/versions/:version', (_call, [id, version]) => ({
    body: versions.find((item) => item.id === id && String(item.version) === version),
  }))
}
