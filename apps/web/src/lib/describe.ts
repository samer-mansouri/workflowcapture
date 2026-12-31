import { humanize } from './format'
import { isSensitiveStep } from './sensitive'
import type { Action, Condition, Definition, Parameter, RawRecordingEvent, Selector } from './types'

/** Text split into plain words, parameter names and literal values so each can be styled. */
export type Fragment = { text: string; type?: 'parameter' | 'value' | 'target' }

export type StepCategory = 'open' | 'type' | 'choose' | 'click' | 'read' | 'check' | 'set' | 'branch' | 'other'

const REFERENCE = /\$\{([A-Za-z_][A-Za-z0-9_]*)\}/g

export function references(text: unknown): string[] {
  return typeof text === 'string' ? Array.from(text.matchAll(REFERENCE), (match) => match[1]) : []
}

export function withReferences(text: string): Fragment[] {
  const fragments: Fragment[] = []
  let position = 0
  for (const match of text.matchAll(REFERENCE)) {
    if (match.index > position) fragments.push({ text: text.slice(position, match.index), type: 'value' })
    fragments.push({ text: humanize(match[1]), type: 'parameter' })
    position = match.index + match[0].length
  }
  if (position < text.length) fragments.push({ text: text.slice(position), type: 'value' })
  return fragments
}

export function formatSelector(selector: Selector): string {
  return selector.role ? `${selector.kind} ${selector.role} "${selector.value}"` : `${selector.kind} ${selector.value}`
}

/** Prefer what a person would call the element over how the page is built. */
function targetName(selectors: Selector[] | null | undefined): Fragment {
  const list = selectors || []
  const readable = list.find((item) => item.kind !== 'css') || list[0]
  return readable ? { text: readable.value, type: 'target' } : { text: 'an element', type: 'target' }
}

export function shortUrl(url: string): string {
  try {
    const parsed = new URL(url)
    return `${parsed.host}${parsed.pathname === '/' ? '' : parsed.pathname}`
  } catch {
    return url
  }
}

export function stepCategory(kind: string): StepCategory {
  switch (kind) {
    case 'navigate':
      return 'open'
    case 'fill':
      return 'type'
    case 'select':
      return 'choose'
    case 'click':
      return 'click'
    case 'read_text':
    case 'extract':
      return 'read'
    case 'wait':
    case 'assert':
      return 'check'
    case 'assign':
      return 'set'
    case 'branch':
      return 'branch'
    default:
      return 'other'
  }
}

export function describeCondition(condition: Condition | null | undefined): Fragment[] {
  if (!condition) return [{ text: 'no condition is set' }]
  const value = condition.value === null || condition.value === undefined ? '' : String(condition.value)
  switch (condition.kind) {
    case 'visible':
      return [targetName(condition.selectors), { text: ' is visible' }]
    case 'text_equals':
      return [targetName(condition.selectors), { text: ' shows ' }, ...withReferences(value)]
    case 'url_equals':
      return [{ text: 'the page address is ' }, ...withReferences(value)]
    case 'url_template':
      return [{ text: 'the page address matches ' }, ...withReferences(value)]
    case 'variable_equals':
      return [
        { text: humanize(condition.variable || 'a value'), type: 'parameter' },
        { text: ' equals ' },
        ...withReferences(value),
      ]
    default:
      return [{ text: String(condition.kind) }]
  }
}

export function describeAction(action: Action): Fragment[] {
  const target = targetName(action.selectors)
  const literal = action.value === null || action.value === undefined ? '' : String(action.value)
  const value: Fragment[] =
    literal && references(literal).length === 0 && isSensitiveStep(action)
      ? [{ text: 'a hidden value' }]
      : literal
        ? withReferences(literal)
        : [{ text: 'an empty value' }]
  switch (action.kind) {
    case 'navigate':
      return [
        { text: 'Open ' },
        ...(references(action.url).length
          ? withReferences(String(action.url))
          : [{ text: shortUrl(action.url || 'an address'), type: 'value' as const }]),
      ]
    case 'fill':
      return [{ text: 'Enter ' }, ...value, { text: ' in ' }, target]
    case 'select':
      return [{ text: 'Choose ' }, ...value, { text: ' in ' }, target]
    case 'click': {
      const role = (action.selectors || []).find((item) => item.role)?.role
      return [{ text: 'Click ' }, target, ...(role ? [{ text: ` ${role}` }] : [])]
    }
    case 'read_text':
    case 'extract':
      return [
        { text: 'Read ' },
        target,
        { text: ' into ' },
        { text: humanize(action.output || 'a value'), type: 'parameter' },
      ]
    case 'assign':
      return [
        { text: 'Set ' },
        { text: humanize(action.output || 'a value'), type: 'parameter' },
        { text: ' to ' },
        ...value,
      ]
    case 'wait':
      return [{ text: 'Wait until ' }, ...describeCondition(action.condition)]
    case 'assert':
      return [{ text: 'Check that ' }, ...describeCondition(action.condition)]
    case 'branch':
      return [{ text: 'Decide: if ' }, ...describeCondition(action.condition)]
    default:
      return [{ text: humanize(action.kind) }]
  }
}

export function describeEvent(event: RawRecordingEvent): Fragment[] {
  const target = targetName(event.selectors)
  const value: Fragment = event.value
    ? { text: event.value, type: 'value' }
    : { text: 'a value that was not recorded' }
  switch (event.kind) {
    case 'navigate':
      return [{ text: 'Opened ' }, { text: shortUrl(event.url), type: 'value' }]
    case 'click':
      return [{ text: 'Clicked ' }, target]
    case 'fill':
      return [{ text: 'Entered ' }, value, { text: ' in ' }, target]
    case 'select':
      return [{ text: 'Chose ' }, value, { text: ' in ' }, target]
    case 'observe':
      return [{ text: 'Saw ' }, value, { text: ' in ' }, target]
    default:
      return [{ text: humanize(event.kind) }]
  }
}

export function plainText(fragments: Fragment[]): string {
  return fragments.map((fragment) => fragment.text).join('')
}

/** Parameters in the order the steps use them. Storage order is alphabetical noise to a reader. */
export function orderedParameters(definition: Definition): Array<[string, Parameter]> {
  const parameters = definition.parameters || {}
  const order: string[] = []
  const add = (name: string | null | undefined) => {
    if (name && name in parameters && !order.includes(name)) order.push(name)
  }
  for (const action of definition.actions || []) {
    references(action.url).forEach(add)
    references(action.value).forEach(add)
    for (const condition of [action.condition, action.postcondition]) {
      add(condition?.variable)
      references(condition?.value).forEach(add)
    }
  }
  Object.keys(parameters).forEach(add)
  return order.map((name) => [name, parameters[name]])
}

export function isWrite(definition: Definition): boolean {
  return definition.risk === 'write'
}

export function needsApproval(definition: Definition): boolean {
  return definition.risk === 'write' || definition.review_required
}

/** Sites the workflow opens directly. Addresses built from parameters are reported separately. */
export function targetSites(definition: Definition): { hosts: string[]; dynamic: boolean } {
  const hosts = new Set<string>()
  let dynamic = false
  for (const action of definition.actions || []) {
    if (action.kind !== 'navigate' || !action.url) continue
    const origin = action.url.split('/').slice(0, 3).join('/')
    if (references(origin).length) {
      dynamic = true
      continue
    }
    try {
      hosts.add(new URL(action.url.replace(REFERENCE, 'value')).host)
    } catch {
      dynamic = true
    }
  }
  return { hosts: Array.from(hosts), dynamic }
}

/**
 * Conditions the worker can use as evidence that the last write happened. This mirrors
 * `confirms_write` in workflowcapture/executor.py: values held by the workflow itself prove nothing.
 */
export function confirmingConditions(definition: Definition): Condition[] {
  const actions = definition.actions || []
  let lastWrite = -1
  actions.forEach((action, index) => {
    if (action.side_effect) lastWrite = index
  })
  if (lastWrite < 0) return []
  const candidates: Array<Condition | null | undefined> = [
    actions[lastWrite].postcondition,
    ...actions
      .slice(lastWrite + 1)
      .filter((action) => action.kind === 'wait' || action.kind === 'assert')
      .map((action) => action.condition),
    ...(definition.postconditions || []),
  ]
  return candidates.filter((item): item is Condition => Boolean(item) && item?.kind !== 'variable_equals')
}

export function latestVersions<T extends { id: string; version: number }>(items: T[]): T[] {
  const latest = new Map<string, T>()
  for (const item of items) {
    const known = latest.get(item.id)
    if (!known || item.version > known.version) latest.set(item.id, item)
  }
  return Array.from(latest.values())
}
