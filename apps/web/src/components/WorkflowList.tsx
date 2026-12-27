import { useMemo } from 'react'
import { formatDate, type ErrorCategory } from '../api'
import type { Workflow } from '../types'
import { EmptyState } from './EmptyState'

type WorkflowListProps = {
  workflows: Workflow[]
  loading: boolean
  error: string | null
  errorCategory?: ErrorCategory
  onRetry: () => void
  onUnauthorized?: () => void
  onSelect: (workflow: Workflow) => void
  onRecord: () => void
}

export function WorkflowList({
  workflows,
  loading,
  error,
  errorCategory,
  onRetry,
  onUnauthorized,
  onSelect,
  onRecord,
}: WorkflowListProps) {
  const latest = useMemo(
    () =>
      Array.from(
        workflows
          .reduce((map, item) => {
            const prior = map.get(item.id)
            if (!prior || item.version > prior.version) map.set(item.id, item)
            return map
          }, new Map<string, Workflow>())
          .values(),
      ),
    [workflows],
  )

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Project workflows</div>
          <h1>Workflows</h1>
          <p className="muted">Persisted workflow definitions and their available versions.</p>
        </div>
        <button type="button" className="primary" onClick={onRecord}>
          ＋ New recording
        </button>
      </div>
      {error ? (
        <EmptyState
          title={errorCategory === 'unauthorized' ? 'Authentication required' : 'Couldn’t load workflows'}
          text={error}
          action={
            <div className="button-row centered">
              <button type="button" className="secondary" onClick={onRetry}>
                Try again
              </button>
              {errorCategory === 'unauthorized' && onUnauthorized && (
                <button type="button" className="primary" onClick={onUnauthorized}>
                  Update credentials
                </button>
              )}
            </div>
          }
        />
      ) : loading ? (
        <div className="loading" role="status" aria-live="polite">
          Loading workflows…
        </div>
      ) : latest.length === 0 ? (
        <EmptyState
          title="No workflows yet"
          text="Create a validated recording to add the first workflow in this project."
          action={
            <button type="button" className="primary" onClick={onRecord}>
              ＋ New recording
            </button>
          }
        />
      ) : (
        <div className="workflow-grid">
          {latest.map((workflow) => (
            <button
              type="button"
              className="workflow-card"
              key={`${workflow.id}-${workflow.version}`}
              onClick={() => onSelect(workflow)}
            >
              <div className="card-top">
                <span className="workflow-icon" aria-hidden="true">
                  ↗
                </span>
                <span className={workflow.definition.risk === 'write' ? 'badge write' : 'badge'}>
                  {workflow.definition.risk}
                </span>
              </div>
              <h2>{workflow.definition.name || workflow.id}</h2>
              <p>{workflow.definition.objective}</p>
              <div className="card-meta">
                <span>v{workflow.version}</span>
                <span>{workflow.definition.actions?.length || 0} actions</span>
                <span>{formatDate(workflow.created_at)}</span>
              </div>
            </button>
          ))}
        </div>
      )}
    </>
  )
}
