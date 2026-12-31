import { apiList } from '../../lib/api'
import {
  confirmingConditions,
  describeCondition,
  isWrite,
  needsApproval,
  orderedParameters,
  targetSites,
} from '../../lib/describe'
import { formatDate, formatDateTime, humanize, plural } from '../../lib/format'
import { describeRules } from '../../lib/inputs'
import { navigate, paths, type WorkflowTab } from '../../lib/router'
import { isSensitiveName } from '../../lib/sensitive'
import { useResource, useSession } from '../../lib/session'
import type { Definition, Workflow } from '../../lib/types'
import { LinkButton } from '../../ui/Button'
import { Empty, Loading, Message, RequestError } from '../../ui/Feedback'
import { Facts, PageHeader, Section, Tabs } from '../../ui/Page'
import { Sentence } from '../../ui/Prose'
import { WriteLabel } from '../../ui/Status'
import { StepTrack } from '../../ui/StepTrack'
import { RunExplorer } from '../runs/RunExplorer'
import { EditTab } from './EditTab'
import { RunTab } from './RunTab'
import { VersionsTab } from './VersionsTab'

export function WorkflowPage({ id, tab, query }: { id: string; tab: WorkflowTab; query: URLSearchParams }) {
  const { credentials } = useSession()
  const versions = useResource(`versions:${id}`, async (signal) => {
    const items = await apiList<Workflow>(`/v1/workflows/${encodeURIComponent(id)}/versions`, credentials, { signal })
    return [...items].sort((a, b) => b.version - a.version)
  })

  if (versions.loading) {
    return (
      <>
        <PageHeader title="Workflow" parent={{ href: paths.workflows(), label: 'Workflows' }} />
        <Loading label="Loading workflow" rows={8} />
      </>
    )
  }
  const list = versions.data || []
  const latest = list[0]
  const requested = query.get('version')
  const workflow = requested ? list.find((item) => String(item.version) === requested) : latest
  if (!workflow || !latest) {
    return (
      <>
        <PageHeader title="Workflow" parent={{ href: paths.workflows(), label: 'Workflows' }} />
        {versions.error ? (
          <RequestError error={versions.error} title="Could not load this workflow" onRetry={() => void versions.reload()} />
        ) : (
          <Empty
            title="This version does not exist"
            action={latest && <LinkButton href={paths.workflow(id)}>Open the latest version</LinkButton>}
          >
            <code>{id}</code> has no version {requested}.
          </Empty>
        )}
      </>
    )
  }

  const pinned = workflow.version === latest.version ? undefined : workflow.version
  const { definition } = workflow
  const tabs: Array<{ tab: WorkflowTab; label: string }> = [
    { tab: 'steps', label: 'Steps' },
    { tab: 'runs', label: 'Runs' },
    { tab: 'versions', label: `Versions (${list.length})` },
    { tab: 'edit', label: 'Edit' },
  ]
  return (
    <>
      <PageHeader
        key={tab === 'run' ? 'run' : 'workflow'}
        title={tab === 'run' ? `Run ${definition.name}` : definition.name}
        parent={
          tab === 'run'
            ? { href: paths.workflow(id, 'steps', { version: pinned }), label: definition.name }
            : { href: paths.workflows(), label: 'Workflows' }
        }
        description={tab === 'run' ? undefined : definition.objective}
        actions={
          tab !== 'run' &&
          tab !== 'edit' && (
            <LinkButton variant="primary" icon="runs" href={paths.workflow(id, 'run', { version: pinned })}>
              Run
            </LinkButton>
          )
        }
      >
        <div className="fact-line">
          <WriteLabel writes={isWrite(definition)} />
          {tab === 'run' ? (
            <span>
              Version {workflow.version}, saved {formatDate(workflow.created_at)}
            </span>
          ) : (
            <VersionPicker versions={list} current={workflow.version} onChange={(version) => navigate(
              paths.workflow(id, tab === 'versions' ? 'steps' : tab, {
                version: version === latest.version ? undefined : version,
              }),
            )} />
          )}
          <code>{workflow.id}</code>
        </div>
      </PageHeader>

      {pinned && tab !== 'versions' && (
        <div className="message-gap">
          <Message tone="info">
            <p>
              {tab === 'edit'
                ? `You are editing version ${pinned}. Saving creates version ${latest.version + 1}; version ${latest.version} stays as it is.`
                : `This is version ${pinned}. The latest is version ${latest.version}.`}
            </p>
          </Message>
        </div>
      )}

      {tab !== 'run' && (
        <Tabs
          label="Workflow"
          items={tabs.map((item) => ({
            href: paths.workflow(id, item.tab, { version: item.tab === 'versions' ? undefined : pinned }),
            label: item.label,
            current: item.tab === tab,
          }))}
        />
      )}

      {tab === 'steps' && <StepsTab workflow={workflow} />}
      {tab === 'run' && (
        <RunTab key={`${workflow.version}:${query.get('from') || ''}`} workflow={workflow} from={query.get('from')} />
      )}
      {tab === 'runs' && <RunExplorer key={id} query={query} workflowId={id} basePath={paths.workflow(id, 'runs')} />}
      {tab === 'versions' && <VersionsTab versions={list} query={query} />}
      {tab === 'edit' && (
        <EditTab key={workflow.version} workflow={workflow} nextVersion={latest.version + 1} onSaved={versions.reload} />
      )}
    </>
  )
}

function VersionPicker({
  versions,
  current,
  onChange,
}: {
  versions: Workflow[]
  current: number
  onChange: (version: number) => void
}) {
  if (versions.length === 1) {
    return (
      <span>
        Version {current}, saved {formatDate(versions[0].created_at)}
      </span>
    )
  }
  return (
    <label className="version-picker">
      <span className="visually-hidden">Version</span>
      <select value={current} onChange={(event) => onChange(Number(event.target.value))}>
        {versions.map((item, index) => (
          <option key={item.version} value={item.version}>
            Version {item.version}
            {index === 0 ? ' (latest)' : ''}, {formatDateTime(item.created_at)}
          </option>
        ))}
      </select>
    </label>
  )
}

function StepsTab({ workflow }: { workflow: Workflow }) {
  const { definition } = workflow
  return (
    <div className="split">
      <Section title={plural(definition.actions.length, 'step')} aside={<span className="small muted">Select a step for its details</span>}>
        <StepTrack definition={definition} />
      </Section>
      <aside className="side side-first">
        <Readiness definition={definition} />
        <InputSummary definition={definition} />
        {(definition.outputs || []).length > 0 && (
          <Section title="Outputs">
            <p>{(definition.outputs || []).map(humanize).join(', ')}</p>
          </Section>
        )}
      </aside>
    </div>
  )
}

/** What a run needs and what it can prove, derived from the saved definition. */
function Readiness({ definition }: { definition: Definition }) {
  const parameters = orderedParameters(definition)
  const required = parameters.filter(([, item]) => item.required && (item.default === null || item.default === undefined))
  const writes = definition.actions.some((action) => action.side_effect)
  const evidence = confirmingConditions(definition)
  const sites = targetSites(definition)
  return (
    <Section title="To run this">
      {writes && evidence.length === 0 && (
        <div className="message-gap">
          <Message tone="warning" title="A save cannot be confirmed">
            <p>
              No check follows the step that saves data, so every run will end as uncertain. Add a confirmation in Edit.
            </p>
          </Message>
        </div>
      )}
      <div className="facts-column">
        <Facts
          items={[
            {
              label: 'Values',
              value: required.length ? `${plural(required.length, 'value')} to enter` : 'None required',
            },
            {
              label: 'Approval',
              value: needsApproval(definition) ? 'You approve every run before it starts' : 'Not needed',
            },
            (sites.hosts.length > 0 || sites.dynamic) && {
              label: 'Site',
              value: (
                <>
                  {sites.hosts.map((host) => (
                    <div key={host}>
                      <code>{host}</code>
                    </div>
                  ))}
                  {sites.dynamic && 'Set by an input'}
                  <div className="small muted">Must be allowed for this project on the server</div>
                </>
              ),
            },
            evidence.length > 0 && {
              label: 'Counts as saved when',
              value: evidence.map((condition, index) => (
                <div key={index}>
                  <Sentence fragments={describeCondition(condition)} />
                </div>
              )),
            },
          ]}
        />
      </div>
    </Section>
  )
}

function InputSummary({ definition }: { definition: Definition }) {
  const parameters = orderedParameters(definition)
  if (parameters.length === 0) return null
  return (
    <Section title={plural(parameters.length, 'input')}>
      <ul className="input-summary">
        {parameters.map(([name, parameter]) => {
          const notes = [
            parameter.required ? '' : 'Optional',
            isSensitiveName(name) ? 'Hidden while you type and never shown again' : '',
            describeRules(parameter),
            parameter.choices?.length ? `${parameter.choices.length} choices` : '',
          ].filter(Boolean)
          return (
            <li key={name}>
              {humanize(name)}
              {notes.length > 0 && <span className="small muted">{notes.join('. ')}</span>}
            </li>
          )
        })}
      </ul>
    </Section>
  )
}
