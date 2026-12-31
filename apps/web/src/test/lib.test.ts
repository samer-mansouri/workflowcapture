import { describe, expect, it } from 'vitest'
import { compareSteps, sameDefinition, summarizeChanges } from '../lib/diff'
import { confirmingConditions, orderedParameters, targetSites } from '../lib/describe'
import { formatDuration, humanize } from '../lib/format'
import { blankInputs, browserPattern, checkInputs, runParameters } from '../lib/inputs'
import { matchPath } from '../lib/router'
import { isSensitiveName } from '../lib/sensitive'
import type { Definition } from '../lib/types'

const definition: Definition = {
  version: '1', id: 'w', name: 'W', objective: 'o', risk: 'write', review_required: true,
  parameters: { b: { type: 'string', required: true }, a: { type: 'integer', required: false } },
  actions: [
    { id: 'one', kind: 'navigate', url: 'https://crm.test/${a}' },
    { id: 'two', kind: 'click', side_effect: true, selectors: [{ kind: 'css', value: 'b' }] },
  ],
  postconditions: [{ kind: 'variable_equals', variable: 'a', value: 1 }],
}

describe('checking inputs', () => {
  const check = (parameter: object, text: string) =>
    checkInputs([['value', { type: 'string', required: true, ...parameter }]], { value: text })

  it('converts typed values and leaves empty optional ones out', () => {
    expect(check({ type: 'integer' }, '12').inputs).toEqual({ value: 12 })
    expect(check({ type: 'boolean' }, 'false').inputs).toEqual({ value: false })
    expect(check({ required: false }, '')).toEqual({ inputs: {}, errors: {} })
    expect(check({ default: 'x' }, '')).toEqual({ inputs: {}, errors: {} })
    expect(check({ type: 'integer', choices: [1, 2] }, '2').inputs).toEqual({ value: 2 })
  })

  it.each([
    [{}, ''], [{ type: 'integer' }, '1.5'], [{ type: 'number' }, 'abc'], [{ min_length: 3 }, 'ab'],
    [{ max_length: 2 }, 'abc'], [{ pattern: '[0-9]{5}' }, '1234'], [{ choices: ['a'] }, 'b'],
  ])('rejects %j with %j', (parameter, text) => {
    expect(check(parameter, text).errors.value).toBeTruthy()
  })

  it('matches patterns as the server does: the whole value, with accented letters as word characters', () => {
    expect(browserPattern('\\w+')!.test('Beauséjour')).toBe(true)
    expect(browserPattern('[0-9]+')!.test('12a')).toBe(false)
    expect(browserPattern('(?P<year>\\d+)')).toBeNull()
  })
})

describe('leaving optional inputs blank', () => {
  const using = (parameter: object, action: object = {}): Definition => ({
    ...definition,
    parameters: { note: { type: 'string', required: false, ...parameter } },
    actions: [{ id: 'fill', kind: 'fill', value: '${note}', selectors: [{ kind: 'css', value: '#n' }], ...action }],
    postconditions: [],
  })
  const blank = (item: Definition) => checkInputs(runParameters(item), { note: '' }, blankInputs(item))

  it('sends empty text to a step that uses the value, so the run does not stop there', () => {
    expect(blank(using({}))).toEqual({ inputs: { note: '' }, errors: {} })
    expect(blank(using({ default: 'x' }))).toEqual({ inputs: {}, errors: {} })
    expect(blank(using({}, { value: 'fixed' }))).toEqual({ inputs: {}, errors: {} })
  })

  it('asks for a value when the step cannot be given an empty one', () => {
    expect(blank(using({ type: 'integer' })).errors.note).toBeTruthy()
    expect(blank(using({ min_length: 3 })).errors.note).toBeTruthy()
  })

  it('does not insist when the step may be skipped', () => {
    const condition = { kind: 'variable_equals', variable: 'note', value: 1 }
    expect(blank(using({ type: 'integer' }, { condition }))).toEqual({ inputs: {}, errors: {} })
  })
})

describe('describing a workflow', () => {
  it('orders inputs by use and reports sites', () => {
    expect(orderedParameters(definition).map(([name]) => name)).toEqual(['a', 'b'])
    expect(targetSites(definition)).toEqual({ hosts: ['crm.test'], dynamic: false })
    expect(targetSites({ ...definition, actions: [{ id: 'x', kind: 'navigate', url: '${a}/new' }] }).dynamic).toBe(true)
  })

  it('does not count a value held by the workflow as proof of a save', () => {
    expect(confirmingConditions(definition)).toEqual([])
    const visible = { kind: 'visible' as const, selectors: [{ kind: 'css' as const, value: '#ok' }] }
    expect(confirmingConditions({ ...definition, postconditions: [visible] })).toEqual([visible])
  })

  it('writes identifiers and durations for people', () => {
    expect(humanize('vat_number')).toBe('VAT number')
    expect([16, 999, 5000, 5250, 32_100, 90_000, 300_000].map(formatDuration)).toEqual(['16 ms', '999 ms', '5 s', '5.3 s', '32 s', '1 min 30 s', '5 min'])
  })
})

describe('sensitive names', () => {
  it.each(['account_password', 'api_key', 'pin', 'card_number', 'otp'])('hides %s', (name) => expect(isSensitiveName(name)).toBe(true))
  it.each(['shipping', 'zipcode', 'author', 'company_name', 'opinion'])('shows %s', (name) => expect(isSensitiveName(name)).toBe(false))
})

describe('comparing versions', () => {
  it('ignores key order and empty fields', () => {
    const { name, ...rest } = definition
    expect(sameDefinition(definition, { ...rest, outputs: [], name })).toBe(true)
  })

  it('reports an inserted step without calling the others moved', () => {
    const [one, two] = definition.actions
    const next = { ...definition, actions: [{ id: 'zero', kind: 'click' }, one, two] }
    expect(compareSteps(definition, next).map((item) => item.kind)).toEqual(['unchanged', 'unchanged', 'added'])
    expect(summarizeChanges(definition, next)).toBe('1 step added')
    expect(summarizeChanges(definition, { ...definition, actions: [two, one] })).toBe('2 steps moved')
  })
})

describe('addresses', () => {
  it('decodes identifiers and rejects broken ones', () => {
    expect(matchPath('/workflows/:id', '/workflows/a%2Fb')).toEqual({ id: 'a/b' })
    expect(matchPath('/workflows/:id', '/workflows/%E0%A4%A')).toBeNull()
    expect(matchPath('/runs/:id', '/runs')).toBeNull()
  })
})
