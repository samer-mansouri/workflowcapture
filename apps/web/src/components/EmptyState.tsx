import type { ReactNode } from 'react'
import type { ErrorCategory, ValidationDetail } from '../api'

export function EmptyState({ title, text, action }: { title: string; text: string; action?: ReactNode }) {
  return (
    <div className="empty">
      <div className="empty-icon" aria-hidden="true">
        ◌
      </div>
      <h2>{title}</h2>
      <p className="muted">{text}</p>
      {action}
    </div>
  )
}

export function ErrorBox({
  text,
  category = 'failure',
  validationErrors = [],
  action,
}: {
  text: string
  category?: ErrorCategory
  validationErrors?: ValidationDetail[]
  action?: ReactNode
}) {
  const heading =
    category === 'unauthorized'
      ? 'Authentication required'
      : category === 'provider_unavailable'
        ? 'Provider unavailable'
        : category === 'too_large'
          ? 'Payload exceeds limit'
          : category === 'conflict'
            ? 'Approval required'
            : null

  return (
    <div className={`error ${category}`} role="alert">
      {heading && <strong className="error-title">{heading}</strong>}
      <div>{text}</div>
      {validationErrors.length > 0 && (
        <ul className="validation-list">
          {validationErrors.map((item, idx) => (
            <li key={`${item.path}-${idx}`}>
              <code>{item.path}</code>: {item.message}
            </li>
          ))}
        </ul>
      )}
      {action && <div className="error-action">{action}</div>}
    </div>
  )
}

export function LoadingState({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="loading" role="status" aria-live="polite">
      {label}
    </div>
  )
}
