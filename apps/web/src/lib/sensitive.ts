import type { Action } from './types'

export const REDACTED = '[REDACTED]'

// Mirrors SENSITIVE_KEY_PATTERN in workflowcapture/schema.py so the interface hides
// the same fields the server redacts. "Shipping" or "zip code" must stay visible.
const SENSITIVE_NAME = new RegExp(
  [
    'pass(?:word|wd)?|secret|token|csrf|xsrf',
    '(?<![a-z0-9])o?auth(?:n|z|enticat(?:e|ion)|oriz(?:e|ation)|[_-]?(?:code|token|key|secret|header))?(?![a-z0-9])',
    'api[_-]?key|private[_-]?key|cvv|cvc|ssn|totp|bearer|credential|pincode|otpcode',
    'cc[_-]?(?:csc|num(?:ber)?|exp)',
    'session[_ -]?(?:id|token|key)(?![a-z0-9])',
    'card[_ -]?(?:num(?:ber)?|holder|exp(?:ir(?:y|ation))?|csc)',
    'card[_ -]?no(?![a-z0-9])|(?:credit|debit|payment)[_ -]?card',
    '(?:verification|security|one[_ -]?time|otp|2fa|two[_ -]?factor)[_ -]?code(?![a-z0-9])',
    '(?<![a-z0-9])pin[_ -]?code(?![a-z0-9])',
    '(?<![a-z0-9])(?:pin|otp|sid)(?![a-z0-9])',
  ].join('|'),
  'i',
)

export function isSensitiveName(name: string): boolean {
  return SENSITIVE_NAME.test(name)
}

/** True when a literal value on this step would be a secret, for example text typed into a password field. */
export function isSensitiveStep(action: Action): boolean {
  return isSensitiveName(action.id) || (action.selectors || []).some((selector) => isSensitiveName(selector.value))
}
