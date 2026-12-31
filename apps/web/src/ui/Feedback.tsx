import type { ReactNode } from 'react'
import type { ErrorCategory, ErrorInfo } from '../lib/api'
import { useSession } from '../lib/session'
import { Button } from './Button'
import { Icon } from './Icon'

const TITLES: Partial<Record<ErrorCategory, string>> = {
  unauthorized: 'This project key was not accepted',
  provider_unavailable: 'This feature is not set up on the server',
  too_large: 'The recording is too large',
  approval_required: 'This run needs approval',
  not_found: 'Not found',
  network: 'No connection to the server',
}

export function Message({
  tone,
  title,
  children,
  role,
}: {
  tone: 'error' | 'warning' | 'info' | 'success'
  title?: ReactNode
  children?: ReactNode
  role?: 'alert' | 'status' | 'note'
}) {
  return (
    <div className={`message message-${tone}`} role={role}>
      {title && <strong className="message-title">{title}</strong>}
      {children && <div className="message-body">{children}</div>}
    </div>
  )
}

/** Explains a failed request and offers the action that can fix it. */
export function ErrorMessage({
  error,
  title,
  onRetry,
  onReconnect,
}: {
  error: ErrorInfo
  title?: string
  onRetry?: () => void
  onReconnect?: () => void
}) {
  return (
    <Message tone="error" role="alert" title={TITLES[error.category] || title}>
      <p>
        {error.category === 'not_found'
          ? 'It may belong to another project, or the address may be wrong.'
          : error.message}
      </p>
      {error.validationErrors.length > 0 && (
        <ul className="plain-list">
          {error.validationErrors.map((item, index) => (
            <li key={`${item.path}-${index}`}>
              <code>{item.path}</code>: {item.message}
            </li>
          ))}
        </ul>
      )}
      {error.category === 'unauthorized' && onReconnect ? (
        <Button size="small" onClick={onReconnect}>
          Connect again
        </Button>
      ) : onRetry && error.category !== 'not_found' ? (
        <Button size="small" onClick={onRetry}>
          Try again
        </Button>
      ) : null}
    </Message>
  )
}

/** ErrorMessage for connected pages, where the key can be replaced by reconnecting. */
export function RequestError(props: { error: ErrorInfo; title?: string; onRetry?: () => void }) {
  const { disconnect } = useSession()
  return <ErrorMessage {...props} onReconnect={disconnect} />
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <h2>{title}</h2>
      {children && <p>{children}</p>}
      {action && <div className="button-row">{action}</div>}
    </div>
  )
}

/** Placeholder rows that keep the page from jumping when the data arrives. */
export function Loading({ label, rows = 4 }: { label: string; rows?: number }) {
  return (
    <div className="loading" role="status">
      <span className="visually-hidden">{label}</span>
      {Array.from({ length: rows }, (_, index) => (
        <div className="skeleton" key={index} aria-hidden="true" />
      ))}
    </div>
  )
}

export function StaleNotice({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="stale" role="status">
      <Icon name="warning" />
      <span>{message}</span>
      <Button size="small" variant="quiet" onClick={onRetry}>
        Try again
      </Button>
    </div>
  )
}
