import type { ReactNode } from 'react'
import { apiJson } from '../../lib/api'
import { describeAction } from '../../lib/describe'
import { formatDateTime, formatDuration, humanize, shortId } from '../../lib/format'
import { paths } from '../../lib/router'
import { deriveProgress, isFinished, runDuration, runSubject, visibleInputs, type StepProgress } from '../../lib/runs'
import { useResource, useSession } from '../../lib/session'
import type { Definition, Execution, Workflow } from '../../lib/types'
import { LinkButton } from '../../ui/Button'
import { Empty, Loading, RequestError } from '../../ui/Feedback'
import { Link } from '../../ui/Link'
import { PageHeader, Section } from '../../ui/Page'
import { Sentence } from '../../ui/Prose'
import { StatusBadge } from '../../ui/Status'
import { STATE_LABELS } from '../../ui/StepTrack'

type Side = { run: Execution; definition: Definition }

export function CompareRunsPage({ first, second }: { first: string; second: string }) {
  const { credentials } = useSession()
  const sides = useResource(`compare:${first}:${second}`, (signal) =>
    first && second
      ? Promise.all(
          [first, second].map(async (id): Promise<Side> => {
            const run = await apiJson<Execution>(`/v1/executions/${encodeURIComponent(id)}`, credentials, { signal })
            const workflow = await apiJson<Workflow>(
              `/v1/workflows/${encodeURIComponent(run.workflow_id)}/versions/${run.workflow_version}`,
              credentials,
              { signal },
            )
            return { run, definition: workflow.definition }
          }),
        )
      : Promise.resolve([] as Side[]),
  )
  return (
    <>
      <PageHeader title="Compare runs" parent={{ href: paths.runs(), label: 'Runs' }} />
      {sides.loading ? (
        <Loading label="Loading both runs" rows={8} />
      ) : !sides.data ? (
        sides.error && <RequestError error={sides.error} title="Could not load both runs" onRetry={() => void sides.reload()} />
      ) : sides.data.length !== 2 ? (
        <Empty title="Choose two runs" action={<LinkButton href={paths.runs()}>Go to runs</LinkButton>}>
          Select two runs in the list to see how their values and steps differ.
        </Empty>
      ) : (
        <Comparison left={sides.data[0]} right={sides.data[1]} />
      )}
    </>
  )
}

type Row = { key: string; label: ReactNode; left: ReactNode; right: ReactNode; differs: boolean }

function Comparison({ left, right }: { left: Side; right: Side }) {
  const names = [left, right].map(({ run, definition }) => runSubject(run, definition) || `Run ${shortId(run.id)}`)
  const steps = stepRows(left, right)
  const values = valueRows(left, right)
  return (
    <>
      <CompareTable
        names={names}
        ids={[left.run.id, right.run.id]}
        rows={[
          {
            key: 'status',
            label: 'Outcome',
            left: <StatusBadge status={left.run.status} />,
            right: <StatusBadge status={right.run.status} />,
            differs: left.run.status !== right.run.status,
          },
          {
            key: 'workflow',
            label: 'Workflow',
            left: `${left.definition.name}, version ${left.run.workflow_version}`,
            right: `${right.definition.name}, version ${right.run.workflow_version}`,
            differs:
              left.run.workflow_id !== right.run.workflow_id || left.run.workflow_version !== right.run.workflow_version,
          },
          {
            key: 'started',
            label: 'Started',
            left: formatDateTime(left.run.created_at),
            right: formatDateTime(right.run.created_at),
            differs: false,
          },
          {
            key: 'took',
            label: 'Took',
            left: isFinished(left.run.status) ? formatDuration(runDuration(left.run)) : 'Not finished',
            right: isFinished(right.run.status) ? formatDuration(runDuration(right.run)) : 'Not finished',
            differs: false,
          },
          {
            key: 'error',
            label: 'Reported problem',
            left: left.run.error || 'None',
            right: right.run.error || 'None',
            differs: (left.run.error || '') !== (right.run.error || ''),
          },
        ]}
      />
      <Section title="Values" aside={<DifferenceCount rows={values} />}>
        {values.length ? <CompareTable names={names} rows={values} /> : <p className="muted">Neither run used values.</p>}
      </Section>
      <Section title="Steps" aside={<DifferenceCount rows={steps} />}>
        <CompareTable names={names} rows={steps} />
      </Section>
    </>
  )
}

function DifferenceCount({ rows }: { rows: Row[] }) {
  const count = rows.filter((row) => row.differs).length
  return <span className="muted small">{count ? `${count} of ${rows.length} differ` : 'No differences'}</span>
}

function CompareTable({ names, ids, rows }: { names: string[]; ids?: string[]; rows: Row[] }) {
  return (
    <div className="table-frame">
      <table className="table compare">
        <thead>
          <tr>
            <th scope="col">
              <span className="visually-hidden">Part</span>
            </th>
            {names.map((name, index) => (
              <th scope="col" key={index}>
                {ids ? <Link href={paths.run(ids[index])}>{name}</Link> : name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key} data-differs={row.differs || undefined}>
              <th scope="row">
                {row.label}
                {row.differs && <span className="visually-hidden"> (different)</span>}
              </th>
              <td>{row.left}</td>
              <td>{row.right}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function valueRows(left: Side, right: Side): Row[] {
  const a = new Map(visibleInputs(left.run, left.definition).map((item) => [item.name, item]))
  const b = new Map(visibleInputs(right.run, right.definition).map((item) => [item.name, item]))
  const show = (item: { value: unknown; hidden: boolean } | undefined) =>
    !item ? (
      <span className="muted">Not used</span>
    ) : item.hidden ? (
      <span className="muted">Hidden</span>
    ) : item.value === '' ? (
      <span className="muted">Left blank</span>
    ) : (
      <span className="value">{String(item.value)}</span>
    )
  return Array.from(new Set([...a.keys(), ...b.keys()])).map((name) => {
    const one = a.get(name)
    const two = b.get(name)
    return {
      key: name,
      label: humanize(name),
      left: show(one),
      right: show(two),
      // Two hidden values cannot be compared, so no difference is claimed.
      differs: !one || !two || (!one.hidden && !two.hidden && one.value !== two.value),
    }
  })
}

function stepRows(left: Side, right: Side): Row[] {
  const progress = [left, right].map(({ run, definition }) => deriveProgress(run, definition))
  const maps = progress.map((item) => new Map(item.steps.map((step) => [step.action.id, step])))
  const ids = Array.from(new Set([...maps[0].keys(), ...maps[1].keys()]))
  const show = (step: StepProgress | undefined) =>
    !step ? (
      <span className="muted">Not in this version</span>
    ) : (
      <>
        <span className={`step-state step-state-${step.state}`}>{STATE_LABELS[step.state]}</span>
        {step.recoveries.some((event) => event.status === 'repaired') && ' after a repair'}
        {step.durationMs !== null && <span className="muted"> {formatDuration(step.durationMs)}</span>}
        {step.error && <div className="small">{step.error}</div>}
      </>
    )
  const rows: Row[] = ids.map((id) => {
    const one = maps[0].get(id)
    const two = maps[1].get(id)
    return {
      key: id,
      label: <Sentence fragments={describeAction((one || two)!.action)} />,
      left: show(one),
      right: show(two),
      differs: one?.state !== two?.state,
    }
  })
  const [one, two] = progress.map((item) => item.confirmation)
  if (one || two) {
    rows.push({
      key: '__confirmation',
      label: 'Final check',
      left: one ? STATE_LABELS[one] : 'None',
      right: two ? STATE_LABELS[two] : 'None',
      differs: one !== two,
    })
  }
  return rows
}
