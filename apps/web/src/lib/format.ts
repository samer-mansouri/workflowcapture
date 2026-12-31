// The interface is written in English, so dates use one fixed English format rather than the browser locale.
const DATE = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
const DATE_TIME = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
const DATE_TIME_YEAR = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})
const TIME = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' })

function parse(value: string | null | undefined): Date | null {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? null : date
}

export function formatDate(value: string | null | undefined): string {
  const date = parse(value)
  return date ? DATE.format(date) : value || ''
}

export function formatDateTime(value: string | null | undefined): string {
  const date = parse(value)
  if (!date) return value || ''
  // The year matters only when it is not this one.
  return (date.getFullYear() === new Date().getFullYear() ? DATE_TIME : DATE_TIME_YEAR).format(date)
}

export function formatTime(value: string | null | undefined): string {
  const date = parse(value)
  return date ? TIME.format(date) : value || ''
}

export function formatDuration(milliseconds: number | null | undefined): string {
  if (milliseconds === null || milliseconds === undefined || !Number.isFinite(milliseconds)) return ''
  if (milliseconds < 999.5) return `${Math.max(0, Math.round(milliseconds))} ms`
  const seconds = milliseconds / 1000
  if (seconds < 10) return `${seconds.toFixed(1).replace('.0', '')} s`
  if (seconds < 60) return `${Math.round(seconds)} s`
  const whole = Math.round(seconds)
  const rest = whole % 60
  return `${Math.floor(whole / 60)} min${rest ? ` ${rest} s` : ''}`
}

export function millisecondsBetween(start?: string | null, end?: string | null): number | null {
  const from = parse(start)
  const to = parse(end)
  return from && to ? to.valueOf() - from.valueOf() : null
}

export function formatBytes(bytes: number): string {
  return bytes < 1024 ? `${bytes} bytes` : `${(bytes / 1024).toFixed(1)} KB`
}

export function plural(count: number, singular: string, many = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : many}`
}

/** Turn an identifier such as `account_password` into "Account password". */
export function humanize(identifier: string): string {
  const words = identifier
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ')
    .trim()
    .toLowerCase()
  const named = words.replace(/\b(url|id|api|vat|iban|pin)\b/g, (word) => word.toUpperCase())
  return named ? named[0].toUpperCase() + named.slice(1) : identifier
}

export function shortId(id: string): string {
  return id.length > 12 ? id.slice(0, 8) : id
}
