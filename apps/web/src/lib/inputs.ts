import { orderedParameters, references } from './describe'
import type { Definition, Parameter, Scalar } from './types'

/** Form fields keep the text as typed; it is converted once, when the values are checked. */
export type FieldValues = Record<string, string>

export type InputCheck = { inputs: Record<string, Scalar>; errors: Record<string, string> }

export function initialValue(parameter: Parameter): string {
  return parameter.default === undefined || parameter.default === null ? '' : String(parameter.default)
}

/**
 * The server matches patterns with RE2 against the whole value, with `\w` covering accented letters.
 * A pattern this browser cannot express returns null and is left for the server to check.
 */
export function browserPattern(pattern: string): RegExp | null {
  let source = ''
  let inClass = false
  for (let index = 0; index < pattern.length; index += 1) {
    const char = pattern[index]
    if (char === '\\' && index + 1 < pattern.length) {
      const next = pattern[index + 1]
      index += 1
      if (next === 'w') source += inClass ? '\\p{L}\\p{M}\\p{N}_' : '[\\p{L}\\p{M}\\p{N}_]'
      else if (next === 'W' && !inClass) source += '[^\\p{L}\\p{M}\\p{N}_]'
      else source += char + next
      continue
    }
    if (char === '[') inClass = true
    else if (char === ']') inClass = false
    source += char
  }
  try {
    return new RegExp(`^(?:${source})$`, 'u')
  } catch {
    return null
  }
}

function checkValue(text: string, parameter: Parameter): { value: Scalar } | { error: string } {
  if (parameter.choices?.length) {
    const choice = parameter.choices.find((item) => String(item) === text)
    return choice === undefined ? { error: 'Choose one of the listed values.' } : { value: choice }
  }
  switch (parameter.type) {
    case 'boolean':
      return text === 'true' || text === 'false' ? { value: text === 'true' } : { error: 'Choose yes or no.' }
    case 'integer': {
      const value = Number(text)
      return /^[+-]?\d+$/.test(text.trim()) && Number.isSafeInteger(value)
        ? { value }
        : { error: 'Enter a whole number, such as 12.' }
    }
    case 'number': {
      const value = Number(text)
      return text.trim() && Number.isFinite(value) ? { value } : { error: 'Enter a number, such as 12.5.' }
    }
    default: {
      const length = Array.from(text).length
      if (parameter.min_length != null && length < parameter.min_length) {
        return { error: `Enter at least ${parameter.min_length} characters.` }
      }
      if (parameter.max_length != null && length > parameter.max_length) {
        return { error: `Use at most ${parameter.max_length} characters. This has ${length}.` }
      }
      if (parameter.pattern && browserPattern(parameter.pattern)?.test(text) === false) {
        return { error: `Does not match the required format: ${parameter.pattern}` }
      }
      return { value: text }
    }
  }
}

/** Whether an input may be sent as empty text, which leaves the field on the page blank. */
function acceptsEmptyText(parameter: Parameter): boolean {
  return (
    parameter.type === 'string' &&
    !parameter.min_length &&
    !parameter.choices?.length &&
    (!parameter.pattern || browserPattern(parameter.pattern)?.test('') === true)
  )
}

function namesIn(definition: Definition, always: boolean): Set<string> {
  const branches = definition.actions.some((action) => action.kind === 'branch')
  const actions = always ? definition.actions.filter((action) => !branches && !action.condition) : definition.actions
  return new Set(references(JSON.stringify([actions, always ? [] : [definition.preconditions, definition.postconditions]])))
}

/**
 * The inputs of a run, in the order they are used. A step cannot use a value it was not given, so an
 * optional input that every run uses is shown as required when leaving it empty is not possible.
 */
export function runParameters(definition: Definition): Array<[string, Parameter]> {
  const used = namesIn(definition, true)
  return orderedParameters(definition).map(([name, parameter]) => {
    const hasDefault = parameter.default !== undefined && parameter.default !== null
    const needed = used.has(name) && !hasDefault && !acceptsEmptyText(parameter)
    return [name, needed ? { ...parameter, required: true } : parameter]
  })
}

/** Optional text inputs that a step uses. Left blank, they are sent as empty text instead of being left out. */
export function blankInputs(definition: Definition): Set<string> {
  const used = namesIn(definition, false)
  const tested = new Set(
    [
      ...definition.actions.flatMap((action) => [action.condition, action.postcondition]),
      ...(definition.preconditions || []),
      ...(definition.postconditions || []),
    ].map((condition) => condition?.variable),
  )
  return new Set(
    orderedParameters(definition)
      .filter(([name, parameter]) => used.has(name) && !tested.has(name) && acceptsEmptyText(parameter))
      .map(([name]) => name),
  )
}

export function checkInputs(
  parameters: Array<[string, Parameter]>,
  values: FieldValues,
  sendBlank: Set<string> = new Set(),
): InputCheck {
  const inputs: Record<string, Scalar> = {}
  const errors: Record<string, string> = {}
  for (const [name, parameter] of parameters) {
    const text = values[name] ?? ''
    if (text === '') {
      const hasDefault = parameter.default !== undefined && parameter.default !== null
      if (parameter.required && !hasDefault) {
        errors[name] = parameter.type === 'boolean' || parameter.choices?.length ? 'Choose a value.' : 'Enter a value.'
      } else if (!hasDefault && sendBlank.has(name)) {
        inputs[name] = ''
      }
      continue
    }
    const result = checkValue(text, parameter)
    if ('error' in result) errors[name] = result.error
    else inputs[name] = result.value
  }
  return { inputs, errors }
}

/** The rules a person needs before typing, in words. */
export function describeRules(parameter: Parameter): string {
  const rules: string[] = []
  if (parameter.type === 'integer') rules.push('whole number')
  if (parameter.type === 'number') rules.push('number')
  const { min_length: min, max_length: max } = parameter
  if (min != null && max != null) rules.push(min === max ? `exactly ${min} characters` : `${min} to ${max} characters`)
  else if (min != null && min > 1) rules.push(`at least ${min} characters`)
  else if (max != null) rules.push(`at most ${max} characters`)
  if (parameter.pattern) rules.push(`format ${parameter.pattern}`)
  const text = rules.join(', ')
  return text ? text[0].toUpperCase() + text.slice(1) : ''
}
