import type { Action, Definition } from './types'

export type Change<T> = {
  id: string
  kind: 'added' | 'removed' | 'changed' | 'moved' | 'unchanged'
  before?: T
  after?: T
}

/** JSON with stable key order, ignoring fields that are empty in one version and absent in the other. */
export function canonical(value: unknown): string {
  return JSON.stringify(value, (_key, item: unknown) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return item
    return Object.fromEntries(
      Object.entries(item as Record<string, unknown>)
        .filter(([, entry]) => entry !== null && entry !== undefined && !(Array.isArray(entry) && entry.length === 0))
        .sort(([a], [b]) => a.localeCompare(b)),
    )
  })
}

export function sameDefinition(a: Definition, b: Definition): boolean {
  return canonical(a) === canonical(b)
}

function compareRecords<T>(before: Record<string, T>, after: Record<string, T>): Array<Change<T>> {
  const ids = Array.from(new Set([...Object.keys(before), ...Object.keys(after)]))
  return ids.map((id) => {
    if (!(id in before)) return { id, kind: 'added', after: after[id] }
    if (!(id in after)) return { id, kind: 'removed', before: before[id] }
    const kind = canonical(before[id]) === canonical(after[id]) ? 'unchanged' : 'changed'
    return { id, kind, before: before[id], after: after[id] }
  })
}

export function compareSteps(before: Definition, after: Definition) {
  const byId = (definition: Definition) => Object.fromEntries(definition.actions.map((action) => [action.id, action]))
  const changes = compareRecords(byId(before), byId(after))
  // A step has moved only when its order relative to the other shared steps differs.
  const shared = (definition: Definition, other: Definition) => {
    const known = new Set(other.actions.map((action) => action.id))
    return definition.actions.filter((action) => known.has(action.id)).map((action) => action.id)
  }
  const orderBefore = shared(before, after)
  const orderAfter = shared(after, before)
  return changes.map((change) =>
    change.kind === 'unchanged' && orderBefore.indexOf(change.id) !== orderAfter.indexOf(change.id)
      ? { ...change, kind: 'moved' as const }
      : change,
  )
}

export function compareParameters(before: Definition, after: Definition) {
  return compareRecords(before.parameters || {}, after.parameters || {})
}

/** The settings of a step that differ, by name. The step ID identifies it, so it never differs. */
export function changedFields(before: Action, after: Action): string[] {
  const keys = Array.from(new Set([...Object.keys(before), ...Object.keys(after)]))
  return keys.filter((key) => key !== 'id' && canonical({ v: before[key] }) !== canonical({ v: after[key] }))
}

const DETAILS: Array<[keyof Definition, string]> = [
  ['name', 'Name'],
  ['objective', 'Purpose'],
  ['risk', 'Data changes'],
  ['review_required', 'Approval'],
  ['outputs', 'Outputs'],
  ['preconditions', 'Checks before starting'],
  ['postconditions', 'Confirmation'],
]

export function compareDetails(before: Definition, after: Definition) {
  return DETAILS.filter(([key]) => canonical({ v: before[key] }) !== canonical({ v: after[key] })).map(
    ([key, label]) => ({ key, label }),
  )
}

/** A one-line summary such as "1 step changed, 2 inputs added". */
export function summarizeChanges(before: Definition, after: Definition): string {
  const parts: string[] = []
  const count = (changes: Array<Change<unknown>>, noun: string) => {
    for (const kind of ['added', 'removed', 'changed', 'moved'] as const) {
      const total = changes.filter((change) => change.kind === kind).length
      if (total) parts.push(`${total} ${noun}${total === 1 ? '' : 's'} ${kind}`)
    }
  }
  count(compareSteps(before, after), 'step')
  count(compareParameters(before, after), 'input')
  compareDetails(before, after).forEach((item) => parts.push(`${item.label.toLowerCase()} changed`))
  const text = parts.join(', ')
  return text ? text[0].toUpperCase() + text.slice(1) : 'No changes'
}
