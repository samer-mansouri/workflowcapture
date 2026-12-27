import { useEffect, useState } from 'react'
import { apiJson, errorInfo, formatDateTime } from '../api'
import type { Credentials, Execution } from '../types'
import { EmptyState, ErrorBox, LoadingState } from './EmptyState'

type ExecutionListProps = {
  credentials: Credentials
  onSelect: (execution: Execution) => void
  onUnauthorized?: () => void
}

const STATUS_OPTIONS = ['', 'queued', 'running', 'succeeded', 'failed', 'uncertain'] as const

export function ExecutionList({ credentials, onSelect, onUnauthorized }: ExecutionListProps) {
  const [workflowId, setWorkflowId] = useState('')
  const [workflowVersion, setWorkflowVersion] = useState('')
  const [status, setStatus] = useState('')
  const [items, setItems] = useState<Execution[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<ReturnType<typeof errorInfo> | null>(null)
  const [openingId, setOpeningId] = useState<string | null>(null)

  async function loadExecutions(filters = { workflowId, workflowVersion, status }) {
    setLoading(true)
    setError(null)
    try {
      const params = new URLSearchParams()
      if (filters.workflowId.trim()) params.set('workflow_id', filters.workflowId.trim())
      if (filters.workflowVersion.trim()) params.set('workflow_version', filters.workflowVersion.trim())
      if (filters.status) params.set('status', filters.status)
      params.set('limit', '100')
      const qs = params.toString()
      const res = await apiJson<{ items: Execution[] }>(`/v1/executions${qs ? `?${qs}` : ''}`, credentials)
      setItems(res.items || [])
    } catch (cause) {
      setError(errorInfo(cause, 'Could not load executions'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadExecutions()
  }, [credentials])

  async function openDetail(execution: Execution) {
    setOpeningId(execution.id)
    try {
      const full = await apiJson<Execution>(`/v1/executions/${encodeURIComponent(execution.id)}`, credentials)
      onSelect(full)
    } catch {
      onSelect(execution)
    } finally {
      setOpeningId(null)
    }
  }

  function applyFilters(event: React.FormEvent) {
    event.preventDefault()
    void loadExecutions({ workflowId, workflowVersion, status })
  }

  function resetFilters() {
    const empty = { workflowId: '', workflowVersion: '', status: '' }
    setWorkflowId('')
    setWorkflowVersion('')
    setStatus('')
    void loadExecutions(empty)
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Execution history</div>
          <h1>Executions</h1>
          <p className="muted">Filter project workflow runs and inspect step timelines and recovery events.</p>
        </div>
        <button type="button" className="secondary" onClick={() => void loadExecutions()}>
          Refresh
        </button>
      </div>

      <form className="panel filter-bar" onSubmit={applyFilters}>
        <label>
          Workflow ID
          <input
            value={workflowId}
            onChange={(e) => setWorkflowId(e.target.value)}
            placeholder="All workflows"
          />
        </label>
        <label>
          Version
          <input
            type="number"
            min={1}
            value={workflowVersion}
            onChange={(e) => setWorkflowVersion(e.target.value)}
            placeholder="Any"
          />
        </label>
        <label>
          Status
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            {STATUS_OPTIONS.map((option) => (
              <option key={option || 'all'} value={option}>
                {option ? option : 'All statuses'}
              </option>
            ))}
          </select>
        </label>
        <div className="filter-actions">
          <button type="submit" className="primary">
            Apply filters
          </button>
          <button type="button" className="secondary" onClick={resetFilters}>
            Reset
          </button>
        </div>
      </form>

      {error ? (
        <ErrorBox
          text={error.message}
          category={error.category}
          validationErrors={error.validationErrors}
          action={
            error.category === 'unauthorized' && onUnauthorized ? (
              <button type="button" className="secondary small-btn" onClick={onUnauthorized}>
                Update credentials
              </button>
            ) : (
              <button type="button" className="secondary small-btn" onClick={() => void loadExecutions()}>
                Try again
              </button>
            )
          }
        />
      ) : loading ? (
        <LoadingState label="Loading executions…" />
      ) : items.length === 0 ? (
        <EmptyState
          title="No executions found"
          text={
            workflowId || workflowVersion || status
              ? 'No executions match the active filters.'
              : 'Run a workflow version to queue the first execution.'
          }
          action={
            workflowId || workflowVersion || status ? (
              <button type="button" className="secondary" onClick={resetFilters}>
                Clear filters
              </button>
            ) : undefined
          }
        />
      ) : (
        <div className="panel table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Execution</th>
                <th>Workflow</th>
                <th>Status</th>
                <th>Approved</th>
                <th>Created</th>
                <th>Finished</th>
                <th>Detail</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td className="break-cell">
                    <code>{item.id}</code>
                  </td>
                  <td>
                    {item.workflow_id} <span className="muted">v{item.workflow_version}</span>
                  </td>
                  <td>
                    <span className={`status-pill ${item.status}`}>{item.status}</span>
                  </td>
                  <td>{item.approved ? 'Yes' : 'No'}</td>
                  <td>{formatDateTime(item.created_at)}</td>
                  <td>{item.finished_at ? formatDateTime(item.finished_at) : '—'}</td>
                  <td>
                    <button
                      type="button"
                      className="secondary small-btn"
                      disabled={openingId === item.id}
                      onClick={() => void openDetail(item)}
                    >
                      {openingId === item.id ? 'Opening…' : 'Inspect'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
