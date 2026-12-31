import { useEffect, useRef, useState, type FormEvent } from 'react'
import { apiJson, errorInfo, type ErrorInfo } from '../../lib/api'
import {
  confirmingConditions,
  describeAction,
  describeCondition,
  needsApproval,
  orderedParameters,
  targetSites,
} from '../../lib/describe'
import { humanize, plural } from '../../lib/format'
import { checkInputs, describeRules, initialValue, type FieldValues } from '../../lib/inputs'
import { navigate, paths } from '../../lib/router'
import { visibleInputs } from '../../lib/runs'
import { isSensitiveName } from '../../lib/sensitive'
import { useNotify, useResource, useSession } from '../../lib/session'
import type { Execution, Parameter, Scalar, Workflow } from '../../lib/types'
import { Button, LinkButton } from '../../ui/Button'
import { Loading, Message, RequestError } from '../../ui/Feedback'
import { SelectField, TextField } from '../../ui/Field'
import { Icon } from '../../ui/Icon'
import { Link } from '../../ui/Link'
import { Sentence, ValueList } from '../../ui/Prose'

const MAX_SECONDS = 300

/** Values can be copied from an earlier run. The run is loaded by ID so no value ever appears in a URL. */
export function RunTab({ workflow, from }: { workflow: Workflow; from: string | null }) {
  const { credentials } = useSession()
  const source = useResource(`run-source:${from}`, async (signal) =>
    from ? apiJson<Execution>(`/v1/executions/${encodeURIComponent(from)}`, credentials, { signal }) : null,
  )
  if (from && source.loading) return <Loading label="Loading the earlier run" />
  return (
    <>
      {source.error && (
        <div className="message-gap">
          <RequestError error={source.error} title="Could not copy values from the earlier run" onRetry={() => void source.reload()} />
        </div>
      )}
      <RunForm key={source.data?.id || 'new'} workflow={workflow} source={source.data} />
    </>
  )
}

function startingValues(workflow: Workflow, source: Execution | null): FieldValues {
  const copied = new Map(
    (source ? visibleInputs(source) : [])
      .filter((item) => !item.hidden && item.value !== null && item.value !== undefined)
      .map((item) => [item.name, String(item.value)]),
  )
  return Object.fromEntries(
    Object.entries(workflow.definition.parameters || {}).map(([name, parameter]) => [
      name,
      copied.get(name) ?? initialValue(parameter),
    ]),
  )
}

function RunForm({ workflow, source }: { workflow: Workflow; source: Execution | null }) {
  const { credentials } = useSession()
  const notify = useNotify()
  const { definition } = workflow
  const parameters = orderedParameters(definition)
  const approval = needsApproval(definition)

  const [values, setValues] = useState(() => startingValues(workflow, source))
  const [seconds, setSeconds] = useState(String(MAX_SECONDS))
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [reviewed, setReviewed] = useState<Record<string, Scalar> | null>(null)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<ErrorInfo | null>(null)
  const form = useRef<HTMLFormElement>(null)
  const started = useRef(false)

  useEffect(() => {
    if (!started.current) {
      started.current = true
      return
    }
    // Move to the start of the new stage for keyboard and screen reader users.
    window.scrollTo(0, 0)
    document.getElementById(reviewed ? 'review-title' : 'values-title')?.focus({ preventScroll: true })
  }, [reviewed])

  function setValue(name: string, value: string) {
    setValues((previous) => ({ ...previous, [name]: value }))
    setErrors((previous) => {
      if (!(name in previous)) return previous
      const { [name]: _removed, ...rest } = previous
      return rest
    })
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    const check = checkInputs(parameters, values)
    const limit = Number(seconds)
    const found = { ...check.errors }
    if (!Number.isInteger(limit) || limit < 1 || limit > MAX_SECONDS) {
      found.__seconds = `Enter a whole number from 1 to ${MAX_SECONDS}.`
    }
    setErrors(found)
    setFailure(null)
    if (Object.keys(found).length > 0) {
      requestAnimationFrame(() => form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus())
      return
    }
    if (approval) setReviewed(check.inputs)
    else void send(check.inputs, false)
  }

  async function send(inputs: Record<string, Scalar>, approved: boolean) {
    setBusy(true)
    setFailure(null)
    try {
      const run = await apiJson<Execution>(
        `/v1/workflows/${encodeURIComponent(workflow.id)}/versions/${workflow.version}/executions`,
        credentials,
        { method: 'POST', body: JSON.stringify({ inputs, approved, timeout_seconds: Number(seconds) }) },
      )
      notify(approved ? 'Approved. The run is queued.' : 'The run is queued.')
      navigate(paths.run(run.id))
    } catch (cause) {
      const info = errorInfo(cause)
      setBusy(false)
      setFailure(info)
      if (info.category === 'validation') {
        const named = parameters.find(([name]) => info.message.startsWith(`${name} `) || info.message.endsWith(`: ${name}`))
        if (named) setErrors({ [named[0]]: info.message.replace(named[0], '').replace(/^\s*:?\s*/, '') })
        setReviewed(null)
      }
    }
  }

  const failureMessage =
    failure &&
    (failure.category === 'network' ? (
      <Message tone="error" role="alert" title="The connection dropped while the run was being sent">
        <p>
          It may have reached the server. <Link href={paths.workflow(workflow.id, 'runs')}>Check the runs</Link> before you
          send it again.
        </p>
      </Message>
    ) : (
      <RequestError error={failure} title="The run was not accepted" />
    ))

  const stages = approval && (
    <ol className="stages" aria-label="Progress">
      <li aria-current={reviewed ? undefined : 'step'} data-done={reviewed ? true : undefined}>
        <span>{reviewed ? <Icon name="check" size={12} /> : 1}</span>Values
      </li>
      <li aria-current={reviewed ? 'step' : undefined}>
        <span>2</span>Review and approve
      </li>
    </ol>
  )

  if (reviewed) {
    return (
      <>
        {stages}
        <Review
          workflow={workflow}
          inputs={reviewed}
          repeatsUncertain={source?.status === 'uncertain'}
          busy={busy}
          failure={failureMessage}
          onApprove={() => void send(reviewed, true)}
          onBack={() => {
            setFailure(null)
            setReviewed(null)
          }}
        />
      </>
    )
  }

  const errorCount = Object.keys(errors).length
  const copiedHidden = source && visibleInputs(source).some((item) => item.hidden)
  return (
    <>
      {stages}
      <form ref={form} className="run-form" noValidate onSubmit={submit}>
        <h2 id="values-title" tabIndex={-1}>
          {parameters.length ? 'Enter the values for this run' : 'This workflow needs no values'}
        </h2>
        {source && (
          <p className="muted">
            Copied from <Link href={paths.run(source.id)}>an earlier run</Link>.
            {copiedHidden && ' Passwords and other secrets are never kept, so enter them again.'}
          </p>
        )}
        {failureMessage}
        {errorCount > 0 && (
          <Message tone="error" role="alert" title={`${plural(errorCount, 'value needs', 'values need')} attention`} />
        )}
        {parameters.length > 0 && (
          <div className="form-grid">
            {parameters.map(([name, parameter]) => (
              <ParameterField
                key={name}
                name={name}
                parameter={parameter}
                value={values[name] ?? ''}
                error={errors[name]}
                onChange={(value) => setValue(name, value)}
              />
            ))}
          </div>
        )}
        <details className="disclosure" open={'__seconds' in errors || undefined}>
          <summary>
            <Icon name="chevron" size={14} />
            Time limit
          </summary>
          <div>
            <TextField
              className="short-field"
              label="Stop after (seconds)"
              hint={`From 1 to ${MAX_SECONDS}. A run stopped by this limit ends as uncertain.`}
              inputMode="numeric"
              value={seconds}
              error={errors.__seconds}
              onChange={(event) => setSeconds(event.target.value)}
            />
          </div>
        </details>
        <div className="form-actions">
          <Button type="submit" variant="primary" busy={busy}>
            {approval ? 'Review run' : busy ? 'Sending…' : 'Run now'}
          </Button>
          <LinkButton href={paths.workflow(workflow.id)} variant="quiet">
            Cancel
          </LinkButton>
          {approval && <span className="muted">Nothing runs until you approve it.</span>}
        </div>
      </form>
    </>
  )
}

function ParameterField({
  name,
  parameter,
  value,
  error,
  onChange,
}: {
  name: string
  parameter: Parameter
  value: string
  error?: string
  onChange: (value: string) => void
}) {
  const common = {
    label: humanize(name),
    hint: describeRules(parameter) || undefined,
    error,
    optional: !parameter.required,
    name,
    required: parameter.required,
    value,
  }
  if (parameter.choices?.length || parameter.type === 'boolean') {
    const options = parameter.choices?.length
      ? parameter.choices.map((choice) => ({ value: String(choice), label: String(choice) }))
      : [
          { value: 'true', label: 'Yes' },
          { value: 'false', label: 'No' },
        ]
    return (
      <SelectField {...common} onChange={(event) => onChange(event.target.value)}>
        <option value="">{parameter.required ? 'Choose…' : 'Not set'}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </SelectField>
    )
  }
  return (
    <TextField
      {...common}
      secret={isSensitiveName(name)}
      autoComplete="off"
      inputMode={parameter.type === 'integer' ? 'numeric' : parameter.type === 'number' ? 'decimal' : undefined}
      onChange={(event) => onChange(event.target.value)}
    />
  )
}

function Review({
  workflow,
  inputs,
  repeatsUncertain,
  busy,
  failure,
  onApprove,
  onBack,
}: {
  workflow: Workflow
  inputs: Record<string, Scalar>
  repeatsUncertain: boolean
  busy: boolean
  failure: React.ReactNode
  onApprove: () => void
  onBack: () => void
}) {
  const { definition } = workflow
  const parameters = orderedParameters(definition)
  const writes = definition.actions
    .map((action, index) => ({ action, number: index + 1 }))
    .filter(({ action }) => action.side_effect)
  const evidence = confirmingConditions(definition)
  const sites = targetSites(definition)
  const place = sites.hosts.length ? sites.hosts.join(' and ') : 'the application'

  return (
    <section className="review" aria-labelledby="review-title">
      <div className="review-head">
        <h2 id="review-title" tabIndex={-1}>
          {writes.length ? 'This run will save data' : 'This workflow asks for a review'}
        </h2>
        <p>Nothing has run yet. Check the details, then decide.</p>
      </div>
      <div className="review-body">
        {failure}
        {repeatsUncertain && (
          <Message tone="warning" title="The run you copied ended as uncertain">
            <p>It may already have saved this data. Look for the record in {place} first, to avoid a duplicate.</p>
          </Message>
        )}
        <div>
          <h3>What it does</h3>
          <p>
            Version {workflow.version} of {definition.name}: {definition.objective}
          </p>
        </div>
        {writes.length > 0 && (
          <div>
            <h3>Where it saves</h3>
            <ul className="plain-list">
              {writes.map(({ action, number }) => (
                <li key={action.id}>
                  Step {number}: <Sentence fragments={describeAction(action)} /> on <code>{place}</code>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div>
          <h3>Values it will use</h3>
          {parameters.length ? (
            <ValueList
              columns
              items={parameters.map(([name, parameter]) => {
                const sensitive = isSensitiveName(name)
                const value = inputs[name] ?? parameter.default
                return { name, value: sensitive ? null : value, hidden: sensitive && value != null }
              })}
            />
          ) : (
            <p className="muted">None</p>
          )}
        </div>
        {writes.length > 0 && (
          <div>
            <h3>How the save is confirmed</h3>
            {evidence.length ? (
              evidence.map((condition, index) => (
                <p key={index}>
                  After the last step, <Sentence fragments={describeCondition(condition)} />
                </p>
              ))
            ) : (
              <Message tone="warning">
                <p>No check follows the save, so this run will end as uncertain and you will have to check it yourself.</p>
              </Message>
            )}
          </div>
        )}
        <div className="consequences">
          <div>
            <h3>If you approve</h3>
            <ul>
              <li>One run is queued. It cannot be stopped from here.</li>
              {writes.length > 0 && <li>The save is sent once. It is never repeated automatically.</li>}
              {writes.length > 0 && <li>If the save cannot be confirmed, the run ends as uncertain.</li>}
              <li>The time and your project key’s ID are recorded as the approval.</li>
            </ul>
          </div>
          <div>
            <h3>If you do not</h3>
            <ul>
              <li>Nothing is sent and nothing changes.</li>
              <li>No record of this draft is kept.</li>
            </ul>
          </div>
        </div>
      </div>
      <div className="review-actions">
        <Button variant="primary" busy={busy} onClick={onApprove}>
          {busy ? 'Sending…' : 'Approve and run'}
        </Button>
        <Button onClick={onBack} disabled={busy}>
          Change values
        </Button>
        <LinkButton variant="quiet" href={paths.workflow(workflow.id)}>
          Do not run
        </LinkButton>
      </div>
    </section>
  )
}
