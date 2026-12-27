import { useEffect, useState } from 'react'
import { api, apiMessage, formatDate } from '../api'
import type { Credentials, Execution } from '../types'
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
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (isTerminalStatus(execution.status)) return
    const timer = window.setInterval(async () => {
      try {
        const response = await api(`/v1/executions/${encodeURIComponent(initial.id)}`, credentials)
        const body = await response.json()
        if (!response.ok) throw new Error(apiMessage(body, response.status))
        setError(null)
        setExecution(body)
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : 'Could not refresh execution')
      }
    }, 1500)
    return () => window.clearInterval(timer)
  }, [credentials, execution.status, initial.id])

  const terminal = isTerminalStatus(execution.status)

  return (
    <>
      <button className="back" onClick={onBack}>
        ← Workflows
      </button>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Execution monitor</div>
          <h1>{execution.workflow_id}</h1>
          <p className="muted">Execution {execution.id}</p>
        </div>
        <span className={`status-pill ${execution.status}`}>{execution.status}</span>
      </div>
      {error && <ErrorBox text={error} />}
      <section className="panel execution-panel">
        <div className="progress-track" aria-label="Execution status">
          <div
            className={`progress-fill ${terminal ? 'complete' : ''} ${
              execution.status === 'uncertain' ? 'uncertain' : ''
            }`}
          />
        </div>
        <div className="execution-state">
          <strong>{terminal ? terminalHeadline(execution.status) : 'Execution in progress'}</strong>
          <span className="muted">
            {terminal ? formatDate(execution.finished_at || execution.created_at) : 'Refreshing from the API…'}
          </span>
        </div>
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
              <div className="error">{execution.error}</div>
            ) : (
              <pre>{JSON.stringify(execution.outputs, null, 2)}</pre>
            )}
          </div>
        </div>
      </section>
    </>
  )
}
