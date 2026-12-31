export const SENSITIVE_KEY_PATTERN =
  '(?:pass(?:word|wd)?|secret|token|csrf|xsrf|' +
  '(?<![A-Za-z0-9])o?auth(?:n|z|enticat(?:e|ion)|oriz(?:e|ation)|[_-]?(?:code|token|key|secret|header))?(?![A-Za-z0-9])|' +
  'api[_-]?key|private[_-]?key|cvv|cvc|ssn|totp|bearer|credential|pincode|otpcode|' +
  'cc[_-]?(?:csc|cvv|cvc|num(?:ber)?|exp)|' +
  'session[_ -]?(?:id|token|key)(?![A-Za-z0-9])|' +
  'card[_ -]?(?:num(?:ber)?|holder|exp(?:ir(?:y|ation))?|cvv|cvc|csc)|' +
  'card[_ -]?no(?![A-Za-z0-9])|(?:credit|debit|payment)[_ -]?card|' +
  '(?:verification|security|one[_ -]?time|otp|2fa|two[_ -]?factor|cvc|cvv)[_ -]?code(?![A-Za-z0-9])|' +
  '(?<![A-Za-z0-9])(?:auth(?:orization)?|pin)[_ -]?code(?![A-Za-z0-9])|' +
  '(?<![A-Za-z0-9])(?:pin|otp|sid)(?![A-Za-z0-9]))';

export const SENSITIVE_KEY_RE = new RegExp(SENSITIVE_KEY_PATTERN, 'i');
export const SENSITIVE_QUERY_KEY_RE = new RegExp(`^(?:code)$|${SENSITIVE_KEY_PATTERN}`, 'i');
export const SENSITIVE_VALUE_RE = /(?:bearer\s+[A-Za-z0-9._~+/-]+=*|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----)/i;

export function isSensitiveText(value: string): boolean {
  return SENSITIVE_KEY_RE.test(value) || SENSITIVE_VALUE_RE.test(value);
}

function cleanQueryPairs(rawQuery: string, dropSensitiveKeyInValue: boolean): string {
  const params = new URLSearchParams(rawQuery);
  const kept = new URLSearchParams();
  params.forEach((val, key) => {
    if (SENSITIVE_QUERY_KEY_RE.test(key)) return;
    if (SENSITIVE_VALUE_RE.test(val)) return;
    if (dropSensitiveKeyInValue && SENSITIVE_KEY_RE.test(val)) return;
    kept.append(key, val);
  });
  return kept.toString();
}

function cleanFragmentPath(rawPath: string): string {
  if (!rawPath) return '';
  const segments = rawPath.split('/');
  const cleaned: string[] = [];
  let skipNext = false;
  for (const seg of segments) {
    if (skipNext) {
      skipNext = false;
      if (seg) continue;
    }
    if (seg && (SENSITIVE_KEY_RE.test(seg) || SENSITIVE_VALUE_RE.test(seg))) {
      skipNext = true;
      continue;
    }
    cleaned.push(seg);
  }
  const result = cleaned.join('/');
  if ((result === '/' || result === '//') && rawPath !== '/' && rawPath !== '//') {
    return '';
  }
  return result;
}

export function sanitizeFragment(fragment: string): string {
  if (!fragment) return '';
  if (SENSITIVE_VALUE_RE.test(fragment)) return '';
  const qIndex = fragment.indexOf('?');
  if (qIndex !== -1) {
    const cleanPath = cleanFragmentPath(fragment.slice(0, qIndex));
    const cleanQuery = cleanQueryPairs(fragment.slice(qIndex + 1), true);
    if (cleanPath && cleanQuery) return `${cleanPath}?${cleanQuery}`;
    if (cleanQuery) return `?${cleanQuery}`;
    return cleanPath;
  }
  const eqIndex = fragment.indexOf('=');
  if (eqIndex !== -1 && (!fragment.slice(0, eqIndex).includes('/') || fragment.includes('&'))) {
    return cleanQueryPairs(fragment, true);
  }
  return cleanFragmentPath(fragment);
}

export function originOf(url: string): string | null {
  try {
    const u = new URL(url);
    if (u.username || u.password) return null;
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.origin : null;
  } catch {
    return null;
  }
}

export function sanitizeUrl(url: string): string | null {
  try {
    const u = new URL(url);
    if ((u.protocol !== 'http:' && u.protocol !== 'https:') || u.username || u.password) return null;
    const rawQuery = u.search.startsWith('?') ? u.search.slice(1) : u.search;
    u.search = cleanQueryPairs(rawQuery, false);
    const rawHash = u.hash.startsWith('#') ? u.hash.slice(1) : u.hash;
    const cleanHash = sanitizeFragment(rawHash);
    u.hash = cleanHash ? `#${cleanHash}` : '';
    return u.toString();
  } catch {
    return null;
  }
}

export function permitted(url: string, allowed: Set<string>): boolean {
  const origin = originOf(url);
  return !!origin && allowed.has(origin);
}
