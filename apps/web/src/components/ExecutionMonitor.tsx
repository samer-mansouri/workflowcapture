import { useEffect, useMemo, useState } from 'react'
import { api, apiMessage, formatDate, formatDateTime } from '../api'
import type { Action, Credentials, Execution, ExecutionEvent, Selector, Workflow } from '../types'
import { ErrorBox } from './EmptyState'

const TERMINAL_STATUSES = ['succeeded', 'failed', 'cancelled', 'uncertain']

export function isTerminalStatus(status: string) {
  return TERMINAL_STATUSES.includes(status)
}

function terminalHeadline(status: string) {
  switch (status) {
    case 'succeeded':
      return 'Execution succeeded'
    case 'failed':
      return 'Execution failed'
    case 'cancelled':
      return 'Execution cancelled'
    case 'uncertain':
      return 'Execution outcome uncertain'
    default:
      return `Execution ${status}`
  }
}

function formatSelectorValue(value: unknown): string {
  if (!value) return ''
  if (typeof value === 'string') return value
  if (Array.isArray(value)) return value.map(formatSelectorValue).filter(Boolean).join(' | ')
  if (typeof value === 'object') {
    const sel = value as Partial<Selector>
    if (sel.kind && sel.value) {
      return sel.role ? `${sel.kind}(${sel.role}): ${sel.value}` : `${sel.kind}: ${sel.value}`
    }
    return JSON.stringify(value)
  }
  return String(value)
}

function formatEvidenceList(value: unknown): string[] {
  if (!value) return []
  if (Array.isArray(value)) {
    return value.map((item) => (typeof item === 'string' ? item : JSON.stringify(item)))
  }
  return [typeof value === 'string' ? value : JSON.stringify(value)]
}

function RecoveryDetailCard({
  event,
  workflowAction,
  actionError,
}: {
  event: ExecutionEvent
  workflowAction?: Action
  actionError?: string | null
}) {
  const detail = (event.detail || {}) as Record<string, unknown>
  const proposal = (detail.proposal && typeof detail.proposal === 'object'
    ? detail.proposal
    : null) as Record<string, unknown> | null

  const failedSelector =
    detail.failed_selector ??
    detail.failed_selectors ??
    detail.original_selector ??
    detail.original_selectors ??
    (workflowAction?.selectors && workflowAction.selectors.length > 0 ? workflowAction.selectors : null)

  const repairSelectors =
    detail.repaired_selector ??
    detail.repaired_selectors ??
    detail.repair ??
    detail.proposed_selectors ??
    detail.selectors ??
    proposal?.selectors ??
    null

  const rationale =
    (typeof detail.rationale === 'string' && detail.rationale) ||
    (typeof proposal?.rationale === 'string' && proposal.rationale) ||
    (typeof detail.reason === 'string' && detail.reason) ||
    null

  const citedEvidence = formatEvidenceList(
    detail.evidence_refs ?? detail.cited_evidence ?? detail.evidence ?? proposal?.evidence_refs,
  )

  return (
    <div className="recovery-box">
      <div className="recovery-title">Recovery hook {event.status}</div>
      {failedSelector !== null && (
        <div className="recovery-field">
          <span className="muted small">Failed selector:</span>{' '}
          <code>{formatSelectorValue(failedSelector)}</code>
        </div>
      )}
      {actionError && (
        <div className="recovery-field">
          <span className="muted small">Failure error:</span> {actionError}
        </div>
      )}
      {repairSelectors !== null && (
        <div className="recovery-field">
          <span className="muted small">Repair proposal:</span>{' '}
          <code>{formatSelectorValue(repairSelectors)}</code>
        </div>
      )}
      {rationale && (
        <div className="recovery-field">
          <span className="muted small">Rationale:</span> {rationale}
        </div>
      )}
      {citedEvidence.length > 0 && (
        <div className="recovery-field">
          <span className="muted small">Cited evidence:</span>{' '}
          <div className="evidence-inline">
            {citedEvidence.map((item, idx) => (
              <span className="evidence" key={idx}>
                {item}
              </span>
            ))}
          </div>
        </div>
      )}
      {failedSelector === null &&
        repairSelectors === null &&
        !rationale &&
        citedEvidence.length === 0 &&
        Object.keys(detail).length > 0 && (
          <pre>{JSON.stringify(detail, null, 2)}</pre>
        )}
    </div>
  )
}

export function ExecutionMonitor({
  credentials,
  initial,
  onBack,
}: {
  credentials: Credentials
  initial: Execution
  onBack: () => void
}) {
  const [execution, setExecution] = useState(initial)
  const [events, setEvents] = useState<ExecutionEvent[]>(initial.events || [])
  const [workflowActions, setWorkflowActions] = useState<Record<string, Action>>({})
  const [error, setError] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)

  useEffect(() => {
    setExecution(initial)
    setEvents(initial.events || [])
    setWorkflowActions({})
    setError(null)
  }, [initial])

  const hasRecoveryEvent = useMemo(
    () => events.some((event) => event.event_type === 'recovery'),
    [events],
  )

  useEffect(() => {
    if (!hasRecoveryEvent || Object.keys(workflowActions).length > 0) return
    let cancelled = false
    ;(async () => {
      try {
        const res = await api(
          `/v1/workflows/${encodeURIComponent(execution.workflow_id)}/versions/${execution.workflow_version}`,
          credentials,
        )
        if (!res.ok) return
        const wf = (await res.json()) as Workflow
        if (!cancelled && wf?.definition?.actions) {
          setWorkflowActions(Object.fromEntries(wf.definition.actions.map((a) => [a.id, a])))
        }
      } catch {
        // Non-fatal if workflow lookup fails
      }
    })()
    return () => {
      cancelled = true
    }
  }, [credentials, execution.workflow_id, execution.workflow_version, hasRecoveryEvent, workflowActions])

  async function refreshAll(includeEventsFallback = false) {
    setRefreshing(true)
    try {
      const response = await api(`/v1/executions/${encodeURIComponent(initial.id)}`, credentials)
      const body = await response.json()
      if (!response.ok) throw new Error(apiMessage(body, response.status))
      setError(null)
      setExecution(body)
      if (Array.isArray(body.events)) {
        setEvents(body.events)
      } else if (includeEventsFallback) {
        const evRes = await api(`/v1/executions/${encodeURIComponent(initial.id)}/events`, credentials)
        if (evRes.ok) {
          const evBody = await evRes.json()
          if (Array.isArray(evBody.items)) setEvents(evBody.items)
        }
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not refresh execution')
    } finally {
      setRefreshing(false)
    }
  }

  useEffect(() => {
    if (isTerminalStatus(execution.status)) return
    const timer = window.setInterval(() => {
      void refreshAll(false)
    }, 1500)
    return () => window.clearInterval(timer)
  }, [credentials, execution.status, initial.id])

  const orderedEvents = useMemo(
    () => [...events].sort((a, b) => a.seq - b.seq),
    [events],
  )

  const terminal = isTerminalStatus(execution.status)

  return (
    <>
      <button type="button" className="back" onClick={onBack}>
        ← Back
      </button>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Execution detail</div>
          <h1>
            {execution.workflow_id} <span className="muted">v{execution.workflow_version}</span>
          </h1>
          <p className="muted">Execution {execution.id}</p>
        </div>
        <div className="button-row">
          <button
            type="button"
            className="secondary small-btn"
            disabled={refreshing}
            onClick={() => void refreshAll(true)}
          >
            {refreshing ? 'Refreshing…' : 'Refresh events'}
          </button>
          <span className={`status-pill ${execution.status}`}>{execution.status}</span>
        </div>
      </div>

      {error && <ErrorBox text={error} />}

      <section className="panel execution-panel">
        <div className="progress-track" aria-label="Execution status">
          <div
            className={`progress-fill ${terminal ? 'complete' : ''} ${
              execution.status === 'uncertain'
                ? 'uncertain'
                : execution.status === 'failed'
                  ? 'failed'
                  : ''
            }`}
          />
        </div>
        <div className="execution-state">
          <strong>{terminal ? terminalHeadline(execution.status) : 'Execution in progress'}</strong>
          <span className="muted">
            {terminal
              ? formatDate(execution.finished_at || execution.created_at)
              : 'Refreshing from the API…'}
          </span>
        </div>
        {execution.approved && (execution.approved_by || execution.approved_at) && (
          <p className="hint" style={{ marginBottom: 14 }}>
            Approved{execution.approved_by ? ` by ${execution.approved_by}` : ''}
            {execution.approved_at ? ` at ${formatDateTime(execution.approved_at)}` : ''}
          </p>
        )}

        {execution.status === 'uncertain' && (
          <div className="execution-note uncertain" role="note">
            This execution ended with an uncertain outcome and is not being retried. A side effect may already have
            been applied, so check the target system before running the workflow again.
          </div>
        )}

        <div className="execution-grid">
          <div>
            <div className="eyebrow">Inputs</div>
            <pre>{JSON.stringify(execution.inputs, null, 2)}</pre>
          </div>
          <div>
            <div className="eyebrow">Outputs</div>
            {execution.error ? (
              <div className="error" role="alert">
                {execution.error}
              </div>
            ) : (
              <pre>{JSON.stringify(execution.outputs, null, 2)}</pre>
            )}
          </div>
        </div>
      </section>

      <section className="panel section-gap">
        <div className="panel-heading">
          <h2>
            Event timeline <span className="count">{orderedEvents.length} events</span>
          </h2>
          <span className="hint">Ordered by sequence number</span>
        </div>
        {orderedEvents.length === 0 ? (
          <p className="muted small">
            No persisted events attached yet. Use Refresh events to query <code>/v1/executions/{execution.id}/events</code>.
          </p>
        ) : (
          <ol className="timeline">
            {orderedEvents.map((event) => (
              <li key={event.id || `${event.seq}-${event.created_at}`} className={`timeline-item ${event.event_type}`}>
                <div className="timeline-header">
                  <div className="timeline-meta">
                    <span className="step-number">{event.seq}</span>
                    <span className="badge">{event.event_type}</span>
                    {event.action_id && <code>{event.action_id}</code>}
                    {event.kind && <span className="muted small">{event.kind}</span>}
                    <span className={`status-pill ${event.status}`}>{event.status}</span>
                  </div>
                  <span className="hint">{formatDateTime(event.created_at)}</span>
                </div>
                {event.error && (
                  <div className="error timeline-error" role="alert">
                    {event.error}
                  </div>
                )}
                {event.event_type === 'recovery' ? (
                  <RecoveryDetailCard
                    event={event}
                    workflowAction={event.action_id ? workflowActions[event.action_id] : undefined}
                    actionError={
                      orderedEvents.find(
                        (e) =>
                          e.event_type === 'action' &&
                          e.status === 'failed' &&
                          e.action_id === event.action_id,
                      )?.error
                    }
                  />
                ) : event.detail && Object.keys(event.detail).length > 0 ? (
                  <div className="timeline-detail">
                    <code>{JSON.stringify(event.detail)}</code>
                  </div>
                ) : null}
              </li>
            ))}
          </ol>
        )}
      </section>
    </>
  )
}
