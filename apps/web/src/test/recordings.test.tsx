/** @vitest-environment jsdom */
import { act } from 'react'
import { describe, expect, it } from 'vitest'
import { click, customer, field, fill, has, lastCall, on, open, page, posts, report, saved, serveWorkflows, settle, text } from './harness'

const raw = {
  id: 'raw-1', recording_id: 'rec-1', version: '1', name: 'New customer', event_count: 2, size_bytes: 900,
  created_at: '2026-01-05T10:00:00Z',
  recording: {
    version: '1', id: 'rec-1',
    events: [
      { kind: 'fill', url: 'https://crm.test/new', timestamp: 1, value: 'Harbor Lane', selectors: [{ kind: 'label', value: 'Name' }] },
      { kind: 'fill', url: 'https://crm.test/new', timestamp: 2, value: '[REDACTED]', selectors: [{ kind: 'css', value: '#pw' }] },
    ],
  },
}
const compiled = {
  recording_id: 'raw-1', status: 'draft', definition: customer, parameters: {}, model: 'test-model',
  decisions: [{ action_id: 'save', explanation: 'Treated as a save', evidence: ['event 2'] }],
  warnings: ['Check the confirmation'], usage: { total_tokens: 1234 }, compiled_at: '2026-01-05T10:00:00Z',
}

async function openDisclosure(summary: string) {
  const element = Array.from(page().querySelectorAll<HTMLDetailsElement>('details.disclosure')).find(
    (item) => item.querySelector('summary')?.textContent === summary,
  )!
  await act(async () => {
    element.open = true
    element.dispatchEvent(new Event('toggle'))
  })
  await settle()
}

describe('recordings', () => {
  it('imports, shows only the redacted copy, compiles, and saves after correcting an error', async () => {
    serveWorkflows()
    on('GET', '/v1/executions', { body: { items: [] } })
    on('POST', '/v1/recordings/raw', { status: 201, body: raw })
    on('GET', '/v1/recordings/raw/:id', { body: raw })
    await open('/recordings/import')
    await openDisclosure('Paste the recording instead')
    await fill('Recording JSON', '{broken')
    await click('Use this text')
    expect(text()).toContain('This is not valid JSON')

    const original = JSON.stringify({ name: 'New customer', recording: { version: '1', id: 'rec-1', events: [{ value: 'hunter2' }] } })
    await fill('Recording JSON', original)
    await click('Use this text')
    expect(field('Name').value).toBe('New customer')
    await click('Import')
    expect(posts()[0].body.name).toBe('New customer')
    expect(window.location.pathname).toBe('/recordings/raw-1')
    expect(page().innerHTML).not.toContain('hunter2')
    expect(text()).toContain('Entered a hidden value in #pw')

    on('POST', '/v1/recordings/:id/compile', { body: compiled })
    await click('Compile')
    expect(lastCall().body).toEqual({ use_retrieval: true, retrieval_limit: 5 })
    expect(text()).toContain('Check the confirmation')
    expect(text()).toContain('1,234')
    expect(text()).not.toContain('Does this workflow sign in?')
    await openDisclosure('1 decision')
    expect(text()).toContain('Treated as a save')

    on('POST', '/v1/recordings', {
      status: 422,
      body: { detail: { code: 'invalid_workflow', message: 'invalid workflow', errors: [{ loc: ['body', 'workflow', 'name'], msg: 'too short' }] } },
    })
    await fill('Name', '')
    await click('Save workflow')
    expect(text()).toContain('too short')

    serveWorkflows(saved(customer))
    on('POST', '/v1/recordings', { status: 201, body: { ...saved(customer), knowledge: { status: 'failed', error: 'graph offline' } } })
    await fill('Name', 'Create customer')
    await click('Save workflow')
    expect(window.location.pathname).toBe('/workflows/create-customer')
    expect(text()).toContain('Saved version 1. Its steps could not be added to Step search: graph offline')
  })

  it('points out that a draft without a secret input cannot sign in', async () => {
    serveWorkflows()
    on('GET', '/v1/recordings/raw/:id', { body: raw })
    on('POST', '/v1/recordings/:id/compile', { body: { ...compiled, definition: report } })
    await open('/recordings/raw-1')
    await click('Compile')
    expect(text()).toContain('Passwords are never recorded')
  })

  it('says when no compiler is set up and keeps the recording', async () => {
    serveWorkflows()
    on('GET', '/v1/recordings/raw/:id', { body: raw })
    on('POST', '/v1/recordings/:id/compile', {
      status: 503, body: { detail: { code: 'compiler_unconfigured', message: 'No compiler is configured' } },
    })
    await open('/recordings/raw-1')
    await click('Compile')
    expect(text()).toContain('This feature is not set up on the server')
    expect(text()).toContain('No compiler is configured')
    expect(has('Compile')).toBe(true)
  })

  it('lists recordings, or explains how to make one', async () => {
    serveWorkflows()
    on('GET', '/v1/recordings/raw', { body: { items: [] } })
    await open('/recordings')
    expect(text()).toContain('No recordings yet')
  })
})
