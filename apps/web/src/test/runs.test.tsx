/** @vitest-environment jsdom */
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { calls, click, customer, event, lastCall, on, open, page, run, saved, serveWorkflows, settle, text } from './harness'

const started = () => event({ event_type: 'execution', status: 'running' })
const done = (...ids: string[]) => ids.map((id) => event({ action_id: id }))
const states = () => Array.from(page().querySelectorAll('.track-step')).map((step) => step.getAttribute('data-state'))

describe('run page', () => {
  it('follows a run live and stops asking once it has ended', async () => {
    vi.useFakeTimers()
    serveWorkflows(saved(customer))
    let current = run()
    on('GET', '/v1/executions/:id', () => ({ body: current }))
    await open('/runs/run-1')
    expect(text()).toContain('Waiting for the worker')
    expect(states()).toEqual(['pending', 'pending', 'pending', 'pending', 'pending'])

    const events = [started(), ...done('open', 'name')]
    current = run({ status: 'running', events })
    await act(async () => void (await vi.advanceTimersByTimeAsync(1100)))
    expect(states()).toEqual(['done', 'done', 'current', 'pending', 'pending'])
    expect(text()).toContain('2 of 4 done')

    current = run({ status: 'uncertain', finished_at: '2026-01-05T10:01:00Z', error: 'write dispatched but not confirmed', events: [...events, ...done('password', 'save')] })
    await act(async () => void (await vi.advanceTimersByTimeAsync(1100)))
    expect(text()).toContain('the save may or may not have happened')
    expect(text()).toContain('Running it twice could create a duplicate')
    expect(text()).toContain('write dispatched but not confirmed')
    expect(page().querySelector('.outcome-succeeded')).toBeNull()
    expect(states()).toEqual(['done', 'done', 'done', 'done', 'uncertain'])

    const before = calls.length
    await act(async () => void (await vi.advanceTimersByTimeAsync(10_000)))
    expect(calls.length).toBe(before)
  })

  it('keeps the last known state and says so when the connection drops', async () => {
    vi.useFakeTimers()
    serveWorkflows(saved(customer))
    on('GET', '/v1/executions/:id', { body: run({ status: 'running', events: [started(), ...done('open')] }) })
    await open('/runs/run-1')
    on('GET', '/v1/executions/:id', new TypeError('Failed to fetch'))
    await act(async () => void (await vi.advanceTimersByTimeAsync(1100)))
    expect(text()).toContain('This may be out of date')
    expect(states()[0]).toBe('done')
    on('GET', '/v1/executions/:id', { body: run({ status: 'succeeded', events: [started(), ...done('open', 'name', 'password', 'save')] }) })
    await act(async () => void (await vi.advanceTimersByTimeAsync(1100)))
    expect(text()).not.toContain('This may be out of date')
    expect(text()).toContain('Succeeded, and the save was confirmed')
  })

  it('shows where a run failed and that later steps never ran', async () => {
    serveWorkflows(saved(customer))
    on('GET', '/v1/executions/:id', {
      body: run({ status: 'failed', error: 'no match', events: [started(), ...done('open'), event({ action_id: 'name', status: 'failed', error: 'no match' })] }),
    })
    await open('/runs/run-1')
    expect(states()).toEqual(['done', 'failed', 'not_run', 'not_run', 'not_run'])
    expect(text()).toContain('Stopped at step 2')
    expect(text()).toContain('before it reached a step that saves data')
  })

  it('does not claim that unreported steps were skipped when the worker was lost', async () => {
    serveWorkflows(saved(customer))
    on('GET', '/v1/executions/:id', { body: run({ status: 'uncertain', error: 'worker stopped', events: [started(), ...done('open')] }) })
    await open('/runs/run-1')
    expect(states()).toEqual(['done', 'unknown', 'unknown', 'unknown', 'unknown'])
  })

  it('explains a repair at the step it happened, with its evidence', async () => {
    serveWorkflows(saved(customer))
    on('GET', '/v1/executions/:id', {
      body: run({
        status: 'succeeded',
        events: [
          started(),
          ...done('open'),
          event({
            event_type: 'recovery', action_id: 'name', status: 'repaired',
            detail: { selectors: [{ kind: 'label', value: 'Company' }], rationale: 'Same field, new label', evidence_refs: ['r1:name'] },
          }),
          ...done('name', 'password', 'save'),
        ],
      }),
    })
    await open('/runs/run-1')
    const step = page().querySelectorAll('.track-step')[1]
    expect(step.textContent).toContain('Found the element another way and continued')
    expect(step.textContent).toContain('label Company')
    expect(step.textContent).toContain('Same field, new label')
    const evidence = step.querySelector<HTMLDetailsElement>('.disclosure')!
    await act(async () => {
      evidence.open = true
      evidence.dispatchEvent(new Event('toggle'))
    })
    await settle()
    expect(step.textContent).toContain('r1:name')
  })

  it('never shows a secret, even if a server returned one', async () => {
    serveWorkflows(saved(customer))
    on('GET', '/v1/executions/:id', { body: run({ status: 'succeeded', inputs: { customer_name: 'A', account_password: 'leaked' } }) })
    await open('/runs/run-1')
    expect(text()).not.toContain('leaked')
    expect(text()).toContain('Hidden')
  })
})

describe('run list', () => {
  it('filters on the server, keeps the filter in the address, and opens a run', async () => {
    serveWorkflows(saved(customer))
    on('GET', '/v1/executions', (call) => ({ body: { items: [run({ status: call.query.get('status') || 'succeeded' })] } }))
    on('GET', '/v1/executions/:id', { body: run({ status: 'failed' }) })
    await open('/runs')
    await click('Failed')
    expect(window.location.search).toBe('?status=failed')
    expect(lastCall().query.get('status')).toBe('failed')
    await click('Harbor Lane')
    expect(window.location.pathname).toBe('/runs/run-1')
  })

  it('compares two selected runs without comparing hidden values', async () => {
    serveWorkflows(saved(customer))
    const first = run({ id: 'a', status: 'succeeded', events: done('open', 'name', 'password', 'save') })
    const second = run({ id: 'b', status: 'failed', inputs: { customer_name: 'Kestrel', account_password: '[REDACTED]' }, events: [...done('open'), event({ action_id: 'name', status: 'failed', error: 'no match' })] })
    on('GET', '/v1/executions', { body: { items: [second, first] } })
    on('GET', '/v1/executions/:id', (_call, [id]) => ({ body: id === 'a' ? first : second }))
    await open('/runs')
    const boxes = page().querySelectorAll<HTMLInputElement>('tbody input[type=checkbox]')
    await click(boxes[0])
    await click(boxes[1])
    await click('Compare')
    expect(window.location.search).toBe('?first=a&second=b')
    const differing = Array.from(page().querySelectorAll('[data-differs] th')).map((cell) => cell.textContent)
    expect(differing.some((label) => label?.startsWith('Customer name'))).toBe(true)
    expect(differing.some((label) => label?.startsWith('Account password'))).toBe(false)
    expect(text()).toContain('1 of 2 differ')
  })

  it('tells an empty project apart from an empty filter', async () => {
    serveWorkflows(saved(customer))
    on('GET', '/v1/executions', { body: { items: [] } })
    await open('/runs')
    expect(text()).toContain('No runs yet')
    await click('Uncertain')
    expect(text()).toContain('No runs match')
  })
})
