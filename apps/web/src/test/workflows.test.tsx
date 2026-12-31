/** @vitest-environment jsdom */
import { act } from 'react'
import { describe, expect, it } from 'vitest'
import type { Definition } from '../lib/types'
import {
  button, calls, click, customer, field, fill, has, on, open, page, posts, report, run, saved, serveWorkflows, settle, text,
} from './harness'

describe('workflow list', () => {
  it('shows placeholders while loading, then what each workflow does and how its last run ended', async () => {
    let release = () => {}
    const gate = new Promise<void>((resolve) => (release = resolve))
    on('GET', '/v1/workflows', async () => {
      await gate
      return { body: { items: [saved(customer, 1), saved(customer, 2), saved(report)] } }
    })
    on('GET', '/v1/executions', {
      body: { items: [run({ status: 'uncertain' }), run({ id: 'run-0', status: 'succeeded', created_at: '2026-01-04T10:00:00Z' })] },
    })
    await open('/workflows')
    expect(text()).toContain('Loading workflows')
    release()
    await settle()
    const rows = Array.from(page().querySelectorAll('tbody tr')).map((row) => row.textContent || '')
    expect(rows).toHaveLength(2)
    expect(rows[0]).toContain('Create customer')
    expect(rows[0]).toContain('version 2')
    expect(rows[0]).toContain('Saves data')
    expect(rows[0]).toContain('Uncertain')
    expect(rows[1]).toContain('Reads only')
    expect(rows[1]).toContain('Never run')
    expect(page().querySelector('.history')?.getAttribute('aria-label')).toBe('Recent runs: 1 succeeded, 1 uncertain')
  })

  it('lets a failed load be retried and points an empty project to the import page', async () => {
    on('GET', '/v1/workflows', new TypeError('Failed to fetch'))
    on('GET', '/v1/executions', { body: { items: [] } })
    await open('/workflows')
    expect(text()).toContain('No connection to the server')
    expect(text()).not.toContain('Failed to fetch')
    serveWorkflows()
    await click('Try again')
    expect(text()).toContain('No workflows yet')
    await click('Import recording')
    expect(window.location.pathname).toBe('/recordings/import')
  })
})

describe('workflow page', () => {
  it('shows steps, the confirmation, and inputs in the order they are used', async () => {
    serveWorkflows(saved(customer))
    await open('/workflows/create-customer')
    const steps = Array.from(page().querySelectorAll('.track-step')).map((step) => step.querySelector('.track-text')?.textContent)
    expect(steps).toEqual([
      'Open crm.test/new',
      'Enter Customer name in Name',
      'Enter Account password in #pw',
      'Click Save button Saves data',
      'Confirm that h1 shows Customer name',
    ])
    const inputs = Array.from(page().querySelectorAll('.input-summary li')).map((item) => item.firstChild?.textContent)
    expect(inputs).toEqual(['Customer name', 'Account password', 'Shipping'])
  })

  it('warns when nothing can confirm a save', async () => {
    serveWorkflows(saved({ ...customer, postconditions: [] }))
    await open('/workflows/create-customer')
    expect(text()).toContain('every run will end as uncertain')
  })
})

describe('running a workflow', () => {
  it('sends a write only after the values are valid and the review is approved', async () => {
    serveWorkflows(saved(customer, 1), saved(customer, 2))
    on('POST', '/v1/workflows/:id/versions/:version/executions', { status: 202, body: run({ workflow_version: 2 }) })
    on('GET', '/v1/executions/:id', { body: run({ workflow_version: 2 }) })
    await open('/workflows/create-customer/run')
    await click('Review run')
    expect(text()).toContain('2 values need attention')
    expect(field('Customer name').getAttribute('aria-invalid')).toBe('true')

    await fill('Customer name', 'Harbor Lane')
    await fill('Account password', 'hunter2')
    await click('Review run')
    expect(posts()).toHaveLength(0)
    expect(text()).toContain('This run will save data')
    expect(text()).toContain('Harbor Lane')
    expect(text()).toContain('crm.test')
    expect(text()).toContain('It cannot be stopped from here')
    expect(text()).not.toContain('hunter2')

    await click('Change values')
    expect(field('Customer name').value).toBe('Harbor Lane')
    expect(posts()).toHaveLength(0)

    await click('Review run')
    await click('Approve and run')
    expect(posts()).toHaveLength(1)
    expect(posts()[0].path).toBe('/v1/workflows/create-customer/versions/2/executions')
    expect(posts()[0].body).toEqual({
      inputs: { customer_name: 'Harbor Lane', account_password: 'hunter2' },
      approved: true,
      timeout_seconds: 300,
    })
    expect(window.location.href).not.toContain('hunter2')
    expect(window.location.pathname).toBe('/runs/run-1')
  })

  it('runs a reading workflow directly, without claiming an approval', async () => {
    serveWorkflows(saved(report))
    on('POST', '/v1/workflows/:id/versions/:version/executions', { status: 202, body: run({ workflow_id: 'read-report' }) })
    on('GET', '/v1/executions/:id', { body: run({ workflow_id: 'read-report', inputs: {}, approved: false }) })
    await open('/workflows/read-report/run')
    expect(has('Review run')).toBe(false)
    await click('Run now')
    expect(posts()[0].body.approved).toBe(false)
  })

  it('asks for a review when a reading workflow requires one', async () => {
    serveWorkflows(saved({ ...report, review_required: true }))
    await open('/workflows/read-report/run')
    await click('Review run')
    expect(text()).toContain('This workflow asks for a review')
    expect(posts()).toHaveLength(0)
  })

  it('hides secrets while typing but not ordinary fields that look similar', async () => {
    serveWorkflows(saved(customer))
    await open('/workflows/create-customer/run')
    expect(field('Account password').type).toBe('password')
    expect(field('Shipping').type).toBe('text')
  })

  it('copies the values of an earlier run except secrets, and warns after an uncertain one', async () => {
    serveWorkflows(saved(customer))
    on('GET', '/v1/executions/:id', { body: run({ status: 'uncertain' }) })
    await open('/workflows/create-customer/run?from=run-1')
    expect(field('Customer name').value).toBe('Harbor Lane')
    expect(field('Account password').value).toBe('')
    await fill('Account password', 'x')
    await click('Review run')
    expect(text()).toContain('may already have saved this data')
  })

  it('does not suggest a blind retry when the connection drops during approval', async () => {
    serveWorkflows(saved(customer))
    on('POST', '/v1/workflows/:id/versions/:version/executions', new TypeError('Failed to fetch'))
    await open('/workflows/create-customer/run')
    await fill('Customer name', 'Harbor Lane')
    await fill('Account password', 'x')
    await click('Review run')
    await click('Approve and run')
    expect(text()).toContain('It may have reached the server')
    expect(has('Check the runs')).toBe(true)
  })

  it('returns to the values when the server rejects one', async () => {
    serveWorkflows(saved(customer))
    on('POST', '/v1/workflows/:id/versions/:version/executions', {
      status: 422,
      body: { detail: { code: 'invalid_inputs', message: 'customer_name does not match the required pattern' } },
    })
    await open('/workflows/create-customer/run')
    await fill('Customer name', 'Harbor Lane')
    await fill('Account password', 'x')
    await click('Review run')
    await click('Approve and run')
    expect(field('Customer name').getAttribute('aria-invalid')).toBe('true')
    expect(text()).toContain('does not match the required pattern')
  })
})

describe('editing', () => {
  it('saves only real changes and keeps steps connected to a renamed input', async () => {
    serveWorkflows(saved(customer))
    let sent: Definition | undefined
    on('POST', '/v1/workflows/:id/versions', (call) => {
      sent = call.body.workflow
      return { status: 201, body: { ...saved(sent!, 2), knowledge: { status: 'skipped' } } }
    })
    await open('/workflows/create-customer/edit')
    expect((button('Save as version 2') as HTMLButtonElement).disabled).toBe(true)

    await click(/^Customer name customer_name/)
    const name = Array.from(page().querySelectorAll<HTMLInputElement>('.editor-fields input')).find((item) => item.value === 'customer_name')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(name, 'company')
      name.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => {
      name.focus()
      name.blur()
    })
    await settle()
    await click('Save as version 2')
    expect(Object.keys(sent!.parameters!)).toContain('company')
    expect(sent!.actions[1].value).toBe('${company}')
    expect(sent!.postconditions![0].value).toBe('${company}')
    expect(JSON.stringify(sent)).not.toContain('customer_name')
    expect(text()).toContain('Saved version 2.')
    expect(window.location.pathname).toBe('/workflows/create-customer')
  })

  it('asks before leaving unsaved changes and can stay', async () => {
    serveWorkflows(saved(customer))
    await open('/workflows/create-customer/edit')
    await fill('Purpose', 'Something else')
    await click('Runs')
    expect(text()).toContain('Leave without saving?')
    expect(window.location.pathname).toBe('/workflows/create-customer/edit')
    await click('Keep editing')
    expect(field('Purpose').value).toBe('Something else')
    on('GET', '/v1/executions', { body: { items: [] } })
    await click('Runs')
    await click('Leave and discard')
    expect(window.location.pathname).toBe('/runs')
  })

  it('names the step a server validation error refers to', async () => {
    serveWorkflows(saved(customer))
    on('POST', '/v1/workflows/:id/versions', {
      status: 422,
      body: { detail: { code: 'invalid_workflow', message: 'invalid workflow', errors: [{ loc: ['actions', 1, 'selectors'], msg: 'field required' }] } },
    })
    await open('/workflows/create-customer/edit')
    await fill('Purpose', 'Something else')
    await click('Save as version 2')
    expect(text()).toContain('Step 2 (name), selectors: field required')
    expect(field('Purpose').value).toBe('Something else')
  })
})

describe('versions', () => {
  it('compares two versions field by field', async () => {
    const changed: Definition = {
      ...customer,
      actions: customer.actions.map((action) => (action.id === 'save' ? { ...action, timeout_ms: 5000 } : action)),
    }
    serveWorkflows(saved(customer, 1), saved(changed, 2))
    await open('/workflows/create-customer/versions')
    expect(text()).toContain('1 step changed')
    const rows = page().querySelectorAll('.diff tbody tr')
    expect(rows).toHaveLength(1)
    expect(rows[0].textContent).toContain('Time limit')
    expect(rows[0].querySelector('del')?.textContent).toBe('Not set')
    expect(rows[0].querySelector('ins')?.textContent).toBe('5 s')
    expect(calls.every((call) => call.method === 'GET')).toBe(true)
  })
})
