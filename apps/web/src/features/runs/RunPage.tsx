import { useEffect, useState } from 'react'
import { apiJson } from '../../lib/api'
import { describeAction, formatSelector, orderedParameters } from '../../lib/describe'
import { formatDateTime, formatDuration, formatTime, humanize, shortId } from '../../lib/format'
import { usePolling } from '../../lib/polling'
import { paths } from '../../lib/router'
import {
  deriveProgress,
  explainOutcome,
  isFinished,
  runDuration,
  runSubject,
  sortedEvents,
  visibleInputs,
  type RunProgress,
  type StepProgress,
} from '../../lib/runs'
import { useResource, useSession } from '../../lib/session'
import type { Definition, Execution, ExecutionEvent, Selector, Workflow } from '../../lib/types'
import { LinkButton } from '../../ui/Button'
import { Disclosure } from '../../ui/Disclosure'
import { Loading, RequestError, StaleNotice } from '../../ui/Feedback'
import { Icon } from '../../ui/Icon'
import { Link } from '../../ui/Link'
import { Facts, PageHeader, Section } from '../../ui/Page'
import { Sentence, ValueList } from '../../ui/Prose'
import { StepTrack } from '../../ui/StepTrack'

const REFRESH_MS = 1000
const SLOW_QUEUE_MS = 20_000

export function RunPage({ id }: { id: string }) {
  const { credentials } = useSession()
  const run = useResource(`run:${id}`, (signal) =>
    apiJson<Execution>(`/v1/executions/${encodeURIComponent(id)}`, credentials, { signal }),
  )
  const execution = run.data
  const versionKey = execution ? `${execution.workflow_id}@${execution.workflow_version}` : ''
  const workflow = useResource(`run-workflow:${versionKey}`, async (signal) =>
    execution
      ? apiJson<Workflow>(
          `/v1/workflows/${encodeURIComponent(execution.workflow_id)}/versions/${execution.workflow_version}`,
          credentials,
          { signal },
        )
      : null,
  )
  const live = Boolean(execution && !isFinished(execution.status))
  usePolling(live, REFRESH_MS, run.reload)

  const parent = { href: paths.runs(), label: 'Runs' }
  if (!execution) {
    return (
      <>
        <PageHeader title="Run" parent={parent} />
        {run.error ? (
          <RequestError error={run.error} title="Could not load this run" onRetry={() => void run.reload()} />
        ) : (
          <Loading label="Loading run" rows={8} />
        )}
      </>
    )
  }

  const definition = workflow.data?.definition
  const subject = runSubject(execution, definition)
  const name = definition?.name || execution.workflow_id
  const progress = definition && deriveProgress(execution, definition)
  const outputs = Object.entries(execution.outputs || {})
  const rerun = paths.workflow(execution.workflow_id, 'run', { version: execution.workflow_version, from: execution.id })

  return (
    <>
      <PageHeader
        key={id}
        title={subject || `Run ${shortId(execution.id)}`}
        parent={parent}
        actions={isFinished(execution.status) && <LinkButton href={rerun}>Run again with these values</LinkButton>}
      >
        <div className="fact-line">
          <span>
            <Link href={paths.workflow(execution.workflow_id, 'steps', { version: execution.workflow_version })}>{name}</Link>, version{' '}
            {execution.workflow_version}
          </span>
          <span>{formatDateTime(execution.created_at)}</span>
          {isFinished(execution.status) && <span>Took {formatDuration(runDuration(execution))}</span>}
        </div>
      </PageHeader>

      {run.error && (
        <StaleNotice
          message={
            live
              ? `This may be out of date. ${run.error.message} Checking again every second.`
              : `This may be out of date. ${run.error.message}`
          }
          onRetry={() => void run.reload()}
        />
      )}
      <OutcomeBanner execution={execution} definition={definition} progress={progress} />

      <div className="split">
        <div>
          <Section
            title="Steps"
            aside={
              progress && (
                <span className="muted small">
                  {progress.completed} of {progress.steps.length} done
                </span>
              )
            }
          >
            {definition && progress ? (
              <StepTrack definition={definition} progress={progress} renderExtra={(step) => <StepReport step={step} />} />
            ) : workflow.error ? (
              <RequestError
                error={workflow.error}
                title="Could not load the steps of this version"
                onRetry={() => void workflow.reload()}
              />
            ) : (
              <Loading label="Loading steps" />
            )}
          </Section>
          <Section title="Event log">
            <EventLog events={sortedEvents(execution)} />
          </Section>
        </div>
        <aside className="side">
          {outputs.length > 0 && (
            <Section title="Outputs">
              <ValueList items={outputs.map(([key, value]) => ({ name: key, value }))} />
            </Section>
          )}
          <Section title="Values used">
            {Object.keys(execution.inputs).length > 0 ? (
              <ValueList items={visibleInputs(execution, definition)} />
            ) : (
              <p className="muted">
                {definition && orderedParameters(definition).length > 0 ? 'Only defaults' : 'This workflow takes no values.'}
              </p>
            )}
          </Section>
          <Section title="Record">
            <div className="facts-column">
              <Facts
                items={[
                  {
                    label: 'Approval',
                    value: execution.approved ? (
                      <>
                        Approved {formatDateTime(execution.approved_at)}
                        {execution.approved_by && (
                          <div className="small muted">
                            by <code>{execution.approved_by}</code>
                          </div>
                        )}
                      </>
                    ) : (
                      'Not needed'
                    ),
                  },
                  execution.finished_at ? { label: 'Finished', value: formatDateTime(execution.finished_at) } : null,
                  execution.timeout_seconds
                    ? { label: 'Time limit', value: formatDuration(execution.timeout_seconds * 1000) }
                    : null,
                  { label: 'Run ID', value: <code>{execution.id}</code> },
                ]}
              />
            </div>
          </Section>
        </aside>
      </div>
    </>
  )
}

function OutcomeBanner({
  execution,
  definition,
  progress,
}: {
  execution: Execution
  definition?: Definition
  progress?: RunProgress
}) {
  // When a step carries the error, point to it instead of repeating the message.
  const stoppedAt = progress ? progress.steps.findIndex((step) => step.error) : -1
  const outcome = explainOutcome(execution, definition)
  const [now, setNow] = useState(() => Date.now())
  const live = !isFinished(execution.status)
  useEffect(() => {
    if (!live) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [live])
  const waited = now - new Date(execution.created_at).valueOf()
  return (
    <div className={`outcome outcome-${execution.status}`} role="status">
      <span className={`status status-${execution.status}`} aria-hidden="true">
        <span className="status-glyph">
          {execution.status === 'succeeded' && <Icon name="check" size={14} />}
          {execution.status === 'failed' && <Icon name="cross" size={14} />}
          {execution.status === 'uncertain' && <Icon name="question" size={14} />}
        </span>
      </span>
      <div>
        <h2>{outcome.title}</h2>
        {outcome.explanation && <p>{outcome.explanation}</p>}
        {execution.status === 'queued' && waited > SLOW_QUEUE_MS && (
          <p className="outcome-next">
            It has waited {formatDuration(waited)}. Another run may be in progress, or the worker may not be running.
          </p>
        )}
        {outcome.nextStep && <p className="outcome-next">{outcome.nextStep}</p>}
        {progress && stoppedAt >= 0 && isFinished(execution.status) && (
          <p className="outcome-reason">
            Stopped at step {stoppedAt + 1}: <Sentence fragments={describeAction(progress.steps[stoppedAt].action)} />
          </p>
        )}
        {execution.error && stoppedAt < 0 && (
          <p className="outcome-reason">
            Reported by the worker: <code>{execution.error}</code>
          </p>
        )}
      </div>
    </div>
  )
}

const RECOVERY_TITLES: Record<string, string> = {
  repaired: 'Found the element another way and continued',
  proposed: 'A different way to find the element was suggested',
  failed: 'No safe replacement was found for the element',
}

function isSelector(value: unknown): value is Selector {
  return Boolean(value) && typeof value === 'object' && 'kind' in value! && 'value' in value!
}

function DetailValue({ value }: { value: unknown }) {
  if (typeof value === 'string') return <>{value}</>
  if (Array.isArray(value)) {
    return (
      <ul>
        {value.map((item, index) => (
          <li key={index}>
            <code>{isSelector(item) ? formatSelector(item) : typeof item === 'string' ? item : JSON.stringify(item)}</code>
          </li>
        ))}
      </ul>
    )
  }
  return <code>{isSelector(value) ? formatSelector(value) : JSON.stringify(value)}</code>
}

const RECOVERY_LABELS: Record<string, string> = {
  rationale: 'Reason',
  selectors: 'Now finds it by',
}
/** Shown first, because they explain the repair. Anything else is evidence behind a disclosure. */
const RECOVERY_KEYS = ['selectors', 'rationale']

function RecoveryDetail({ detail }: { detail: Record<string, unknown> }) {
  const main = RECOVERY_KEYS.filter((key) => key in detail)
  const rest = Object.keys(detail).filter((key) => !main.includes(key))
  const list = (keys: string[]) => (
    <dl className="event-detail">
      {keys.map((key) => (
        <div key={key}>
          <dt>{RECOVERY_LABELS[key] || humanize(key)}</dt>
          <dd>
            <DetailValue value={detail[key]} />
          </dd>
        </div>
      ))}
    </dl>
  )
  return (
    <>
      {main.length > 0 && list(main)}
      {rest.length > 0 && <Disclosure summary="Evidence">{list(rest)}</Disclosure>}
    </>
  )
}

/** What happened at a step beyond success: its error, and any attempt to recover from it. */
function StepReport({ step }: { step: StepProgress }) {
  if (!step.error && step.recoveries.length === 0) return null
  return (
    <>
      {step.recoveries.map((event) => (
        <div className="step-event" key={event.id}>
          <strong>
            <Icon name="repair" size={14} />
            {RECOVERY_TITLES[event.status] || humanize(event.status)}
          </strong>
          {event.error && <span>{event.error}</span>}
          {event.detail && <RecoveryDetail detail={event.detail} />}
        </div>
      ))}
      {step.error && (
        <div className={`step-event ${step.state === 'uncertain' ? 'step-event-uncertain' : 'step-event-error'}`}>
          <span>{step.error}</span>
        </div>
      )}
    </>
  )
}

function EventLog({ events }: { events: ExecutionEvent[] }) {
  if (events.length === 0) return <p className="muted">Nothing has been reported yet.</p>
  return (
    <Disclosure summary={`Show all ${events.length} events as reported by the worker`}>
      <div className="table-frame">
        <table className="table table-stack">
          <thead>
            <tr>
              <th scope="col">Time</th>
              <th scope="col">Event</th>
              <th scope="col">Step</th>
              <th scope="col">Detail</th>
            </tr>
          </thead>
          <tbody>
            {events.map((event) => (
              <tr key={event.id}>
                <td className="number">{formatTime(event.created_at)}</td>
                <td data-label="Event">
                  {humanize(event.event_type)} {event.status}
                </td>
                <td data-label="Step">{event.action_id && <code>{event.action_id}</code>}</td>
                <td data-label="Detail">
                  {event.error}
                  {event.detail && Object.keys(event.detail).length > 0 && (
                    <code className="event-raw">{JSON.stringify(event.detail)}</code>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Disclosure>
  )
}

