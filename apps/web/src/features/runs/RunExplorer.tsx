import { useEffect, useState } from 'react'
import { apiList, errorInfo, type ErrorInfo } from '../../lib/api'
import { latestVersions } from '../../lib/describe'
import { formatDateTime, formatDuration, shortId } from '../../lib/format'
import { usePolling } from '../../lib/polling'
import { navigate, paths } from '../../lib/router'
import {
  RUN_STATUSES,
  STATUS_LABELS,
  deriveProgress,
  isFinished,
  runDuration,
  runSubject,
  wasRepaired,
} from '../../lib/runs'
import { useResource, useSession } from '../../lib/session'
import type { Execution } from '../../lib/types'
import { useWorkflows } from '../../lib/workflows'
import { Button, LinkButton } from '../../ui/Button'
import { Empty, Loading, RequestError, StaleNotice } from '../../ui/Feedback'
import { SelectField } from '../../ui/Field'
import { Link } from '../../ui/Link'
import { StatusBadge } from '../../ui/Status'
import { StepStrip } from '../../ui/StepTrack'

const PAGE_SIZE = 50
const REFRESH_MS = 3000

/** A filtered list of runs. Filters live in the address so a view can be reloaded or shared. */
export function RunExplorer({
  query,
  basePath,
  workflowId,
}: {
  query: URLSearchParams
  basePath: string
  /** Fixed when the list belongs to one workflow. */
  workflowId?: string
}) {
  const { credentials } = useSession()
  const workflows = useWorkflows()
  const requestedStatus = query.get('status') || ''
  const status = (RUN_STATUSES as string[]).includes(requestedStatus) ? requestedStatus : ''
  const workflow = workflowId || query.get('workflow') || ''
  const version = /^[1-9]\d*$/.test(query.get('version') || '') ? query.get('version')! : ''

  const search = new URLSearchParams()
  if (workflow) search.set('workflow_id', workflow)
  if (version && workflow) search.set('workflow_version', version)
  if (status) search.set('status', status)
  const filter = search.toString()

  const [count, setCount] = useState(PAGE_SIZE)
  const [selected, setSelected] = useState<string[]>([])
  const [moreError, setMoreError] = useState<ErrorInfo | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  useEffect(() => {
    setCount(PAGE_SIZE)
    setSelected([])
    setMoreError(null)
  }, [filter])

  const runs = useResource(`runs:${filter}`, (signal) => fetchRuns(0, count, signal))
  const items = runs.data || []
  const active = items.some((run) => !isFinished(run.status))
  usePolling(active, REFRESH_MS, runs.reload)

  async function fetchRuns(offset: number, wanted: number, signal?: AbortSignal) {
    const results: Execution[] = []
    // The API returns at most 500 runs per request.
    while (results.length < wanted) {
      const limit = Math.min(500, wanted - results.length)
      const page = await apiList<Execution>(
        `/v1/executions?${filter ? `${filter}&` : ''}limit=${limit}&offset=${offset + results.length}`,
        credentials,
        { signal },
      )
      results.push(...page)
      if (page.length < limit) break
    }
    return results
  }

  async function loadMore() {
    setLoadingMore(true)
    setMoreError(null)
    try {
      const wanted = count + PAGE_SIZE
      runs.setData(await fetchRuns(0, wanted))
      setCount(wanted)
    } catch (cause) {
      setMoreError(errorInfo(cause))
    } finally {
      setLoadingMore(false)
    }
  }

  function applyFilter(change: { status?: string; workflow?: string; version?: string }) {
    const next = { status, workflow: workflowId ? '' : workflow, version, ...change }
    const params = new URLSearchParams()
    if (next.workflow) params.set('workflow', next.workflow)
    if (next.version && (workflowId || next.workflow)) params.set('version', next.version)
    if (next.status) params.set('status', next.status)
    const text = params.toString()
    navigate(text ? `${basePath}?${text}` : basePath, { replace: true })
  }

  const all = workflows.data || []
  const versions = all
    .filter((item) => item.id === workflow)
    .map((item) => item.version)
    .sort((a, b) => b - a)
  const filtered = Boolean(status || version || (!workflowId && workflow))
  // Two selected runs always stay in the list order: older first.
  const ordered = [...selected].sort(
    (a, b) => items.findIndex((run) => run.id === b) - items.findIndex((run) => run.id === a),
  )

  return (
    <>
      <div className="toolbar">
        <div className="filter-group" role="group" aria-label="Outcome">
          {['', ...RUN_STATUSES].map((value) => (
            <button
              key={value || 'all'}
              type="button"
              aria-pressed={status === value}
              onClick={() => applyFilter({ status: value })}
            >
              {value ? STATUS_LABELS[value] : 'All'}
            </button>
          ))}
        </div>
        {!workflowId && (
          <SelectField
            label="Workflow"
            className="grow"
            value={workflow}
            onChange={(event) => applyFilter({ workflow: event.target.value, version: '' })}
          >
            <option value="">All workflows</option>
            {workflow && !all.some((item) => item.id === workflow) && <option value={workflow}>{workflow}</option>}
            {latestVersions(all).map((item) => (
              <option key={item.id} value={item.id}>{`${item.definition.name} (${item.id})`}</option>
            ))}
          </SelectField>
        )}
        {workflow && versions.length > 1 && (
          <SelectField label="Version" value={version} onChange={(event) => applyFilter({ version: event.target.value })}>
            <option value="">All versions</option>
            {versions.map((item) => (
              <option key={item} value={item}>{`Version ${item}`}</option>
            ))}
          </SelectField>
        )}
      </div>

      {runs.data && runs.error && (
        <StaleNotice message={`Not up to date. ${runs.error.message}`} onRetry={() => void runs.reload()} />
      )}
      {runs.loading ? (
        <Loading label="Loading runs" rows={6} />
      ) : !runs.data && runs.error ? (
        <RequestError error={runs.error} title="Could not load the runs" onRetry={() => void runs.reload()} />
      ) : items.length === 0 ? (
        filtered ? (
          <Empty
            title="No runs match"
            action={<Button onClick={() => applyFilter({ status: '', workflow: '', version: '' })}>Show all runs</Button>}
          >
            Nothing in this project fits these filters.
          </Empty>
        ) : (
          <Empty
            title="No runs yet"
            action={
              <LinkButton href={workflowId ? paths.workflow(workflowId, 'run') : paths.workflows()}>
                {workflowId ? 'Run this workflow' : 'Choose a workflow'}
              </LinkButton>
            }
          >
            Every run is kept here with its values, steps and outcome.
          </Empty>
        )
      ) : (
        <div className="table-frame">
          <table className="table table-stack table-runs">
            <thead>
              <tr>
                <th scope="col">
                  <span className="visually-hidden">Compare</span>
                </th>
                <th scope="col">Outcome</th>
                <th scope="col">Run</th>
                <th scope="col">Progress</th>
                <th scope="col">Started</th>
                <th scope="col">Took</th>
              </tr>
            </thead>
            <tbody>
              {items.map((run) => {
                const definition = workflows.definitionFor(run.workflow_id, run.workflow_version)
                const progress = definition && deriveProgress(run, definition)
                const subject = runSubject(run, definition)
                const name = subject || `Run ${shortId(run.id)}`
                const checked = selected.includes(run.id)
                return (
                  <tr key={run.id}>
                    <td className="cell-check">
                      <input
                        type="checkbox"
                        aria-label={`Select ${name} to compare`}
                        checked={checked}
                        disabled={!checked && selected.length === 2}
                        onChange={() =>
                          setSelected(checked ? selected.filter((id) => id !== run.id) : [...selected, run.id])
                        }
                      />
                    </td>
                    <td>
                      <StatusBadge status={run.status} />
                    </td>
                    <td>
                      <Link className="row-title" href={paths.run(run.id)}>
                        {name}
                      </Link>
                      <div className="row-note">
                        {workflowId ? '' : `${definition?.name || run.workflow_id}, `}
                        version {run.workflow_version}
                        {wasRepaired(run) && ', repaired a step'}
                      </div>
                    </td>
                    <td data-label="Progress">
                      {progress ? <StepStrip progress={progress} status={run.status} /> : null}
                    </td>
                    <td data-label="Started" className="number">
                      {formatDateTime(run.created_at)}
                    </td>
                    <td data-label="Took" className="number">
                      {isFinished(run.status) ? formatDuration(runDuration(run)) : ''}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {moreError && <RequestError error={moreError} title="Could not load more runs" onRetry={() => void loadMore()} />}
      {items.length >= count && !moreError && (
        <div className="form-actions">
          <Button busy={loadingMore} onClick={() => void loadMore()}>
            {loadingMore ? 'Loading…' : 'Show older runs'}
          </Button>
        </div>
      )}
      {selected.length > 0 && (
        <div className="selection-bar" role="status">
          <span>{selected.length === 1 ? 'Select one more run to compare' : 'Two runs selected'}</span>
          <div className="button-row">
            <Button size="small" variant="quiet" onClick={() => setSelected([])}>
              Clear
            </Button>
            {selected.length === 2 && (
              <LinkButton size="small" href={paths.compareRuns(ordered[0], ordered[1])}>
                Compare
              </LinkButton>
            )}
          </div>
        </div>
      )}
    </>
  )
}
