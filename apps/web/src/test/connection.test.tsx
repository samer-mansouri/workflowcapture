/** @vitest-environment jsdom */
import { describe, expect, it } from 'vitest'
import { CREDENTIALS_KEY } from '../lib/api'
import { button, calls, click, customer, field, fill, has, lastCall, on, open, page, saved, serveWorkflows, text } from './harness'

describe('connection', () => {
  it('explains a refused key, then connects with trimmed values kept in this tab only', async () => {
    on('GET', '/v1/workflows', { status: 403, body: { detail: { code: 'forbidden', message: 'invalid project key' } } })
    await open('/workflows', { connected: false })
    expect(field('Project key').type).toBe('password')
    await fill('Project ID', '  demo ')
    await fill('Project key', ' secret-key ')
    await click('Connect')
    expect(text()).toContain('This project key was not accepted')
    expect(sessionStorage.getItem(CREDENTIALS_KEY)).toBeNull()

    serveWorkflows(saved(customer))
    on('GET', '/v1/executions', { body: { items: [] } })
    await click('Connect')
    expect(page().querySelector('h1')?.textContent).toBe('Workflows')
    expect(lastCall().headers).toMatchObject({ Authorization: 'Bearer secret-key', 'X-Project-ID': 'demo' })
    expect(JSON.parse(sessionStorage.getItem(CREDENTIALS_KEY)!)).toEqual({ projectId: 'demo', token: 'secret-key' })
    expect(localStorage.length).toBe(0)
    expect(text()).not.toContain('secret-key')
  })

  it('ignores credentials left in localStorage', async () => {
    localStorage.setItem(CREDENTIALS_KEY, JSON.stringify({ projectId: 'old', token: 'old' }))
    await open('/', { connected: false })
    expect(text()).toContain('Connect to a project')
    expect(calls).toHaveLength(0)
  })

  it('offers to reconnect when the key stops working, and forgets it on disconnect', async () => {
    on('GET', '/v1/workflows', { status: 401, body: { detail: { code: 'unauthorized', message: 'invalid key' } } })
    on('GET', '/v1/executions', { status: 401, body: { detail: { code: 'unauthorized', message: 'invalid key' } } })
    await open('/runs')
    expect(text()).toContain('This project key was not accepted')
    expect(has('Try again')).toBe(false)
    await click('Connect again')
    expect(text()).toContain('Connect to a project')
    expect(sessionStorage.getItem(CREDENTIALS_KEY)).toBeNull()
  })

  it('reports server readiness without inventing an account system', async () => {
    serveWorkflows()
    on('GET', '/ready', { status: 503, body: { status: 'not_ready' } })
    await open('/settings')
    expect(text()).toContain('Running, but not ready')
    expect(text()).toContain('There are no user accounts')
    expect(text()).not.toContain('test-key')
    on('GET', '/ready', { body: { status: 'ready' } })
    await click('Check again')
    expect(text()).toContain('Ready. The API and its database are responding.')
    await click('Disconnect')
    expect(button('Connect')).toBeTruthy()
  })
})
