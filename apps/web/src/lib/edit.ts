import type { ErrorInfo } from './api'
import { humanize } from './format'
import type { Action, Condition, Definition, Parameter } from './types'

const PARAMETER_NAME = /^[A-Za-z_][A-Za-z0-9_]*$/

export function checkParameterName(name: string, others: string[]): string | null {
  if (!PARAMETER_NAME.test(name)) return 'Use letters, digits and underscores, starting with a letter.'
  if (others.includes(name)) return 'Another input already has this name.'
  return null
}

/** Rename an input everywhere it is used, so steps keep pointing at it. */
export function renameParameter(definition: Definition, from: string, to: string): Definition {
  const text = <T,>(value: T): T =>
    typeof value === 'string' ? (value.split(`\${${from}}`).join(`\${${to}}`) as unknown as T) : value
  const condition = <T extends Condition | null | undefined>(item: T): T =>
    item
      ? { ...item, value: text(item.value), ...(item.variable === from ? { variable: to } : {}) }
      : item
  return {
    ...definition,
    parameters: Object.fromEntries(
      Object.entries(definition.parameters || {}).map(([name, value]) => [name === from ? to : name, value]),
    ),
    outputs: (definition.outputs || []).map((name) => (name === from ? to : name)),
    actions: definition.actions.map((action) => ({
      ...action,
      url: text(action.url),
      value: text(action.value),
      condition: condition(action.condition),
      postcondition: condition(action.postcondition),
    })),
    preconditions: (definition.preconditions || []).map(condition),
    postconditions: (definition.postconditions || []).map(condition),
  }
}

export function stepsUsing(definition: Definition, parameter: string): number[] {
  const needle = `\${${parameter}}`
  return definition.actions.flatMap((action, index) => {
    const conditions = [action.condition, action.postcondition]
    const used =
      [action.url, action.value, ...conditions.map((item) => item?.value)].some(
        (value) => typeof value === 'string' && value.includes(needle),
      ) || conditions.some((item) => item?.variable === parameter)
    return used ? [index + 1] : []
  })
}

function unusedName(base: string, taken: (name: string) => boolean): string {
  let index = 1
  while (taken(`${base}_${index}`)) index += 1
  return `${base}_${index}`
}

export function newParameterName(definition: Definition): string {
  return unusedName('input', (name) => name in (definition.parameters || {}))
}

export function newStep(definition: Definition): Action {
  const ids = new Set(definition.actions.map((action) => action.id))
  return {
    id: unusedName('step', (name) => ids.has(name)),
    kind: 'fill',
    selectors: [{ kind: 'css', value: '' }],
    value: '',
    side_effect: false,
  }
}

const USES: Record<string, Array<keyof Action>> = {
  navigate: ['url'],
  click: ['selectors'],
  fill: ['selectors', 'value'],
  select: ['selectors', 'value'],
  read_text: ['selectors', 'output'],
  extract: ['selectors', 'output'],
  wait: ['condition'],
  assert: ['condition'],
  assign: ['value', 'output'],
  branch: ['condition', 'then', 'otherwise'],
}

export function stepUses(kind: string, field: keyof Action): boolean {
  return (USES[kind] || []).includes(field)
}

/** Change what a step does, dropping settings that belonged to the previous kind. */
export function changeKind(action: Action, kind: string): Action {
  const next: Action = { ...action, kind }
  for (const field of ['url', 'value', 'output', 'then', 'otherwise', 'selectors'] as const) {
    if (!stepUses(kind, field)) delete next[field]
  }
  if (stepUses(kind, 'selectors') && !next.selectors?.length) next.selectors = [{ kind: 'css', value: '' }]
  if (stepUses(kind, 'condition') && !next.condition) next.condition = newCondition()
  if (!stepUses(kind, 'condition') && stepUses(action.kind, 'condition')) delete next.condition
  if (!['click', 'fill', 'select'].includes(kind)) next.side_effect = false
  return next
}

export function newCondition(): Condition {
  return { kind: 'visible', selectors: [{ kind: 'css', value: '' }] }
}

export function changeConditionKind(condition: Condition, kind: Condition['kind']): Condition {
  const usesSelectors = kind === 'visible' || kind === 'text_equals'
  return {
    kind,
    ...(usesSelectors
      ? { selectors: condition.selectors?.length ? condition.selectors : [{ kind: 'css', value: '' }] }
      : {}),
    ...(kind === 'visible' ? {} : { value: condition.value ?? '' }),
    ...(kind === 'variable_equals' ? { variable: condition.variable ?? '' } : {}),
  }
}

export function changeParameterType(parameter: Parameter, type: Parameter['type']): Parameter {
  return {
    type,
    required: parameter.required,
    ...(type === 'string'
      ? { min_length: parameter.min_length, max_length: parameter.max_length, pattern: parameter.pattern }
      : {}),
  }
}

/** Point server validation errors at the step or input a person sees, instead of an array index. */
export function locateErrors(error: ErrorInfo, definition: Definition): ErrorInfo {
  return {
    ...error,
    validationErrors: error.validationErrors.map((item) => {
      const step = item.path.match(/actions\.(\d+)(?:\.(.+))?/)
      if (step) {
        const index = Number(step[1])
        const id = definition.actions[index]?.id
        return { ...item, path: `Step ${index + 1}${id ? ` (${id})` : ''}${step[2] ? `, ${step[2]}` : ''}` }
      }
      const parameter = item.path.match(/parameters\.([A-Za-z0-9_]+)/)
      if (parameter) return { ...item, path: `Input ${humanize(parameter[1])}` }
      return { ...item, path: item.path.replace(/^(?:body\.)?workflow\.?/, '') || 'Workflow' }
    }),
  }
}
