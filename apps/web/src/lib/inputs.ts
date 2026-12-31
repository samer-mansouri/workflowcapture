import type { Parameter, Scalar } from './types'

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

export function checkInputs(parameters: Array<[string, Parameter]>, values: FieldValues): InputCheck {
  const inputs: Record<string, Scalar> = {}
  const errors: Record<string, string> = {}
  for (const [name, parameter] of parameters) {
    const text = values[name] ?? ''
    if (text === '') {
      const hasDefault = parameter.default !== undefined && parameter.default !== null
      if (parameter.required && !hasDefault) {
        errors[name] = parameter.type === 'boolean' || parameter.choices?.length ? 'Choose a value.' : 'Enter a value.'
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
