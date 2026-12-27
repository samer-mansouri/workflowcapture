import { useEffect, useState } from 'react'
import { apiJson, errorInfo, formatDateTime } from '../api'
import type { AuditEvent, Credentials } from '../types'
import { EmptyState, ErrorBox, LoadingState } from './EmptyState'

export function AuditLog({
  credentials,
  onUnauthorized,
}: {
  credentials: Credentials
  onUnauthorized?: () => void
}) {
  const [events, setEvents] = useState<AuditEvent[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<ReturnType<typeof errorInfo> | null>(null)

  async function loadAudit() {
    setLoading(true)
    setError(null)
    try {
      const data = await apiJson<{ items: AuditEvent[] }>('/v1/audit-events?limit=100', credentials)
      setEvents(data.items || [])
    } catch (cause) {
      setError(errorInfo(cause, 'Could not load audit events'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadAudit()
  }, [credentials])

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Project governance</div>
          <h1>Audit log</h1>
          <p className="muted">Persisted project mutations and execution queuing events.</p>
        </div>
        <button type="button" className="secondary" onClick={() => void loadAudit()}>
          Refresh
        </button>
      </div>

      {error ? (
        <ErrorBox
          text={error.message}
          category={error.category}
          action={
            error.category === 'unauthorized' && onUnauthorized ? (
              <button type="button" className="secondary small-btn" onClick={onUnauthorized}>
                Update credentials
              </button>
            ) : (
              <button type="button" className="secondary small-btn" onClick={() => void loadAudit()}>
                Try again
              </button>
            )
          }
        />
      ) : loading ? (
        <LoadingState label="Loading audit log…" />
      ) : events.length === 0 ? (
        <EmptyState title="No audit events yet" text="Project actions will appear here once recorded." />
      ) : (
        <div className="panel table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Action</th>
                <th>Actor</th>
                <th>Resource</th>
                <th>Detail</th>
                <th>Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {events.map((ev) => (
                <tr key={ev.id}>
                  <td>
                    <code>{ev.action}</code>
                  </td>
                  <td>{ev.actor}</td>
                  <td className="break-cell">
                    {ev.resource_type}: <code>{ev.resource_id}</code>
                  </td>
                  <td className="break-cell">
                    {ev.detail ? <code>{JSON.stringify(ev.detail)}</code> : '—'}
                  </td>
                  <td>{formatDateTime(ev.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
