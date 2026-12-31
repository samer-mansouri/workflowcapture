/** @vitest-environment jsdom */
import { describe, expect, it } from 'vitest'
import { click, customer, fill, lastCall, on, open, page, run, saved, serveWorkflows, text } from './harness'

describe('step search', () => {
  it('shows connected steps beside matches by wording', async () => {
    serveWorkflows()
    on('GET', '/v1/capabilities/search', {
      body: {
        query: 'save', limit: 5,
        items: [{ key: 'k1', action: 'save_customer', description: 'Save the customer', origin: 'https://crm.test', project: 'demo', depth: 1, score: 0.82, vector_score: 0.5, provenance: { seed_keys: ['seed'], prerequisites: ['open form'], references: [], selectors: [] } }],
        vector_baseline: [{ id: 'v1', score: 0.7, payload: { key: 'k2', description: 'Open the form' } }],
      },
    })
    await open('/search')
    await fill('What does the step do?', ' save ')
    await click('Search')
    expect(lastCall().query.get('q')).toBe('save')
    expect(text()).toContain('Save the customer')
    expect(text()).toContain('1 step away from a match')
    expect(text()).toContain('Matches by wording alone')
    expect(text()).toContain('Open the form')
  })

  it('says when search is not set up', async () => {
    serveWorkflows()
    on('GET', '/v1/capabilities/search', { status: 503, body: { detail: { code: 'retrieval_unconfigured', message: 'Retrieval is not configured' } } })
    await open('/search')
    await fill('What does the step do?', 'save')
    await click('Search')
    expect(text()).toContain('This feature is not set up on the server')
  })
})

describe('audit log', () => {
  it('describes events in words, links to what they concern, and keeps the raw detail', async () => {
    serveWorkflows(saved(customer))
    on('GET', '/v1/audit-events', {
      body: {
        items: [
          { id: '1', actor: 'api-key:abc', action: 'execution.queued', resource_type: 'execution', resource_id: 'run-1', detail: { approved: true }, created_at: '2026-01-05T10:00:00Z' },
          { id: '2', actor: 'api-key:abc', action: 'recording.created', resource_type: 'workflow', resource_id: 'create-customer', detail: { version: 1 }, created_at: '2026-01-04T10:00:00Z' },
          { id: '3', actor: 'api-key:abc', action: 'something.new', resource_type: 'thing', resource_id: 'x', created_at: '2026-01-04T09:00:00Z' },
        ],
      },
    })
    on('GET', '/v1/executions/:id', { body: run() })
    await open('/audit')
    expect(text()).toContain('Approved and queued a run')
    expect(text()).toContain('Saved Create customer, version 1')
    expect(text()).toContain('Something new x')
    expect(Array.from(page().querySelectorAll('main h2')).map((item) => item.textContent)).toEqual(['5 Jan 2026', '4 Jan 2026'])
    await click('Details')
    expect(text()).toContain('api-key:abc')
    await click('a run')
    expect(window.location.pathname).toBe('/runs/run-1')
  })
})
