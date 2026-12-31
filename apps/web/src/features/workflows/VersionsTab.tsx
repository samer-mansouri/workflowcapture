import type { ReactNode } from 'react'
import { describeAction, describeCondition, formatSelector, references, withReferences } from '../../lib/describe'
import { changedFields, compareDetails, compareParameters, compareSteps, summarizeChanges, type Change } from '../../lib/diff'
import { formatDateTime, formatDuration, humanize } from '../../lib/format'
import { describeRules } from '../../lib/inputs'
import { navigate, paths } from '../../lib/router'
import { isSensitiveStep } from '../../lib/sensitive'
import type { Action, Condition, Definition, Parameter, Workflow } from '../../lib/types'
import { LinkButton } from '../../ui/Button'
import { SelectField } from '../../ui/Field'
import { Link } from '../../ui/Link'
import { Section } from '../../ui/Page'
import { Sentence } from '../../ui/Prose'

const KIND_LABELS = { added: 'Added', removed: 'Removed', changed: 'Changed', moved: 'Moved', unchanged: 'Same' }

export function VersionsTab({ versions, query }: { versions: Workflow[]; query: URLSearchParams }) {
  const id = versions[0].id
  const find = (value: string | null) => versions.find((item) => String(item.version) === value)
  const after = find(query.get('to')) || versions[0]
  const before = find(query.get('from')) || versions[versions.indexOf(after) + 1] || versions[1]
  const compare = (from: number, to: number) => navigate(paths.workflow(id, 'versions', { from, to }), { replace: true })

  return (
    <>
      <Section title="Saved versions">
        <div className="table-frame">
          <table className="table table-stack">
            <thead>
              <tr>
                <th scope="col">Version</th>
                <th scope="col">Saved</th>
                <th scope="col">Compared with the one before</th>
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {versions.map((item, index) => {
                const previous = versions[index + 1]
                return (
                  <tr key={item.version}>
                    <td>
                      <Link className="row-title" href={paths.workflow(id, 'steps', { version: index ? item.version : null })}>
                        Version {item.version}
                      </Link>
                      {index === 0 && <span className="row-note"> (latest)</span>}
                    </td>
                    <td data-label="Saved" className="nowrap">
                      {formatDateTime(item.created_at)}
                    </td>
                    <td data-label="Changes">
                      {previous ? summarizeChanges(previous.definition, item.definition) : 'First version'}
                    </td>
                    <td>
                      <LinkButton size="small" variant="quiet" href={paths.workflow(id, 'edit', { version: index ? item.version : null })}>
                        Edit<span className="visually-hidden"> version {item.version}</span>
                      </LinkButton>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </Section>
      {before && (
        <Section title="Compare">
          <div className="toolbar">
            <SelectField label="From" value={before.version} onChange={(event) => compare(Number(event.target.value), after.version)}>
              {versions.map((item) => (
                <option key={item.version} value={item.version}>{`Version ${item.version}`}</option>
              ))}
            </SelectField>
            <SelectField label="To" value={after.version} onChange={(event) => compare(before.version, Number(event.target.value))}>
              {versions.map((item) => (
                <option key={item.version} value={item.version}>{`Version ${item.version}`}</option>
              ))}
            </SelectField>
          </div>
          <Comparison before={before.definition} after={after.definition} />
        </Section>
      )}
    </>
  )
}

function conditionsText(conditions: Condition[] | undefined) {
  if (!conditions?.length) return 'None'
  return conditions.map((condition, index) => (
    <div key={index}>
      <Sentence fragments={describeCondition(condition)} />
    </div>
  ))
}

function detailValue(definition: Definition, key: keyof Definition) {
  switch (key) {
    case 'risk':
      return definition.risk === 'write' ? 'Saves data' : 'Reads only'
    case 'review_required':
      return definition.review_required ? 'Needed for every run' : 'Not needed'
    case 'outputs':
      return (definition.outputs || []).map(humanize).join(', ') || 'None'
    case 'preconditions':
      return conditionsText(definition.preconditions)
    case 'postconditions':
      return conditionsText(definition.postconditions)
    default:
      return String(definition[key] ?? '')
  }
}

function parameterText(parameter: Parameter) {
  return [
    parameter.required ? 'Required' : 'Optional',
    { string: 'text', integer: 'whole number', number: 'number', boolean: 'yes or no' }[parameter.type],
    parameter.type === 'string' ? describeRules(parameter).toLowerCase() : '',
    parameter.choices?.length ? `one of ${parameter.choices.join(', ')}` : '',
    parameter.default != null ? 'has a default' : '',
  ]
    .filter(Boolean)
    .join(', ')
}

const FIELD_LABELS: Record<string, string> = {
  kind: 'Action',
  selectors: 'Finds the element by',
  timeout_ms: 'Time limit',
  retries: 'Retries',
  side_effect: 'Saves data',
  url: 'Address',
  output: 'Stores as',
  postcondition: 'Then checks that',
  depends_on: 'Depends on',
  otherwise: 'Otherwise',
}

function fieldText(action: Action, key: string): ReactNode {
  const value = action[key]
  if (key === 'value' && isSensitiveStep(action) && references(value).length === 0) return value ? 'A hidden value' : 'Not set'
  if (key === 'side_effect') return value ? 'Yes' : 'No'
  if (value === null || value === undefined || (Array.isArray(value) && value.length === 0)) return 'Not set'
  if (key === 'timeout_ms') return formatDuration(Number(value))
  if (key === 'selectors') {
    return (action.selectors || []).map((selector, index) => (
      <div key={index}>
        <code>{formatSelector(selector)}</code>
      </div>
    ))
  }
  if (key === 'condition' || key === 'postcondition') return <Sentence fragments={describeCondition(action[key])} />
  if (Array.isArray(value)) return value.map(String).join(', ')
  if (typeof value === 'string') return <Sentence fragments={withReferences(value)} />
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

function Comparison({ before, after }: { before: Definition; after: Definition }) {
  const steps = compareSteps(before, after).filter((item) => item.kind !== 'unchanged')
  const inputs = compareParameters(before, after).filter((item) => item.kind !== 'unchanged')
  const details = compareDetails(before, after)
  if (!steps.length && !inputs.length && !details.length) return <p className="muted">These versions are identical.</p>

  const position = (definition: Definition, id: string) => definition.actions.findIndex((action) => action.id === id) + 1
  const row = (key: string, kind: Change<unknown>['kind'], subject: ReactNode, from: ReactNode, to: ReactNode) => (
    <tr key={key}>
      <td>{subject}</td>
      <td data-label="Change" className="diff-kind">
        {KIND_LABELS[kind]}
      </td>
      <td data-label="Before">{from && <del>{from}</del>}</td>
      <td data-label="After">{to && <ins>{to}</ins>}</td>
    </tr>
  )
  return (
    <div className="table-frame">
      <table className="table table-stack diff">
        <thead>
          <tr>
            <th scope="col">Part</th>
            <th scope="col">Change</th>
            <th scope="col">Before</th>
            <th scope="col">After</th>
          </tr>
        </thead>
        <tbody>
          {details.map((item) => row(`d-${item.key}`, 'changed', item.label, detailValue(before, item.key), detailValue(after, item.key)))}
          {inputs.map((item) =>
            row(
              `i-${item.id}`,
              item.kind,
              `Input ${humanize(item.id)}`,
              item.before && parameterText(item.before),
              item.after && parameterText(item.after),
            ),
          )}
          {steps.flatMap((item) => {
            const action = (item.after || item.before)!
            const number = item.after ? position(after, item.id) : position(before, item.id)
            const subject = (
              <>
                Step {number}: <Sentence fragments={describeAction(action)} />
              </>
            )
            if (item.kind === 'moved') {
              return [row(`s-${item.id}`, 'moved', subject, `Step ${position(before, item.id)}`, `Step ${position(after, item.id)}`)]
            }
            if (!item.before || !item.after) {
              return [row(`s-${item.id}`, item.kind, subject, item.before && 'In this version', item.after && 'In this version')]
            }
            const { before: from, after: to } = item
            return changedFields(from, to).map((key) =>
              row(
                `s-${item.id}-${key}`,
                'changed',
                <>
                  {subject}
                  <div className="row-note">{FIELD_LABELS[key] || humanize(key)}</div>
                </>,
                fieldText(from, key),
                fieldText(to, key),
              ),
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
