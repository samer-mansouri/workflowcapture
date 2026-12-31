import { useMemo, useState } from 'react'
import { apiList } from '../../lib/api'
import { isWrite, latestVersions } from '../../lib/describe'
import { formatDateTime, plural } from '../../lib/format'
import { paths } from '../../lib/router'
import { useResource, useSession } from '../../lib/session'
import type { Execution } from '../../lib/types'
import { useWorkflows } from '../../lib/workflows'
import { LinkButton } from '../../ui/Button'
import { Empty, Loading, RequestError, StaleNotice } from '../../ui/Feedback'
import { TextField } from '../../ui/Field'
import { Link } from '../../ui/Link'
import { PageHeader } from '../../ui/Page'
import { StatusBadge, WriteLabel } from '../../ui/Status'
import { RunHistory } from '../../ui/StepTrack'

const RUN_WINDOW = 200
const HISTORY_LENGTH = 10

export function WorkflowListPage() {
  const { credentials } = useSession()
  const workflows = useWorkflows()
  const runs = useResource('workflow-list-runs', (signal) =>
    apiList<Execution>(`/v1/executions?limit=${RUN_WINDOW}`, credentials, { signal }),
  )
  const [search, setSearch] = useState('')

  const rows = useMemo(() => {
    const byWorkflow = new Map<string, Execution[]>()
    for (const run of runs.data || []) byWorkflow.set(run.workflow_id, [...(byWorkflow.get(run.workflow_id) || []), run])
    return latestVersions(workflows.data || [])
      .map((workflow) => ({ workflow, runs: byWorkflow.get(workflow.id) || [] }))
      .sort((a, b) =>
        (b.runs[0]?.created_at || b.workflow.created_at).localeCompare(a.runs[0]?.created_at || a.workflow.created_at),
      )
  }, [workflows.data, runs.data])

  const term = search.trim().toLowerCase()
  const visible = rows.filter(
    ({ workflow }) =>
      !term ||
      [workflow.id, workflow.definition.name, workflow.definition.objective].some((text) =>
        text.toLowerCase().includes(term),
      ),
  )
  const olderRunsExist = (runs.data?.length || 0) >= RUN_WINDOW

  return (
    <>
      <PageHeader
        title="Workflows"
        actions={
          rows.length > 0 && (
            <LinkButton href={paths.importRecording()} icon="upload">
              Import recording
            </LinkButton>
          )
        }
      />
      {workflows.data && workflows.error && (
        <StaleNotice message={`Could not refresh the list. ${workflows.error.message}`} onRetry={() => void workflows.reload()} />
      )}
      {workflows.data && runs.error && (
        <StaleNotice message={`Run history is missing. ${runs.error.message}`} onRetry={() => void runs.reload()} />
      )}
      {workflows.loading ? (
        <Loading label="Loading workflows" />
      ) : !workflows.data && workflows.error ? (
        <RequestError error={workflows.error} title="Could not load the workflows" onRetry={() => void workflows.reload()} />
      ) : rows.length === 0 ? (
        <Empty
          title="No workflows yet"
          action={
            <LinkButton href={paths.importRecording()} variant="primary" icon="upload">
              Import recording
            </LinkButton>
          }
        >
          Record a task with the browser extension, export it, and import the file here. WorkflowCapture turns it into a
          workflow you can review and run.
        </Empty>
      ) : (
        <>
          {rows.length > 5 && (
            <div className="toolbar">
              <TextField
                className="grow"
                label="Find a workflow"
                type="search"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </div>
          )}
          {visible.length === 0 ? (
            <Empty title="No match">No workflow name, purpose or ID contains “{search.trim()}”.</Empty>
          ) : (
            <div className="table-frame">
              <table className="table table-stack">
                <thead>
                  <tr>
                    <th scope="col">Workflow</th>
                    <th scope="col">Effect</th>
                    <th scope="col">Last run</th>
                    <th scope="col">Recent runs</th>
                    <th scope="col">
                      <span className="visually-hidden">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map(({ workflow, runs: history }) => {
                    const last = history[0]
                    return (
                      <tr key={workflow.id}>
                        <td>
                          <Link className="row-title" href={paths.workflow(workflow.id)}>
                            {workflow.definition.name}
                          </Link>
                          <div>{workflow.definition.objective}</div>
                          <div className="row-note">
                            <code>{workflow.id}</code>, version {workflow.version},{' '}
                            {plural(workflow.definition.actions.length, 'step')}
                          </div>
                        </td>
                        <td data-label="Effect">
                          <WriteLabel writes={isWrite(workflow.definition)} />
                        </td>
                        <td data-label="Last run">
                          {last ? (
                            <div>
                              <StatusBadge status={last.status} />
                              <div className="row-note">
                                <Link href={paths.run(last.id)}>{formatDateTime(last.created_at)}</Link>
                              </div>
                            </div>
                          ) : (
                            <span className="muted">
                              {runs.loading ? 'Loading…' : runs.error ? 'Not known' : olderRunsExist ? 'Not recently' : 'Never run'}
                            </span>
                          )}
                        </td>
                        <td data-label="Recent runs">
                          {history.length > 0 && (
                            <RunHistory
                              statuses={history
                                .slice(0, HISTORY_LENGTH)
                                .map((run) => run.status)
                                .reverse()}
                            />
                          )}
                        </td>
                        <td>
                          <LinkButton size="small" href={paths.workflow(workflow.id, 'run')}>
                            Run<span className="visually-hidden"> {workflow.definition.name}</span>
                          </LinkButton>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </>
  )
}
