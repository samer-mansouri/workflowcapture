import { useEffect, useRef, useState } from 'react'
import { describeAction, orderedParameters, stepCategory } from '../../lib/describe'
import {
  changeKind,
  changeParameterType,
  checkParameterName,
  newCondition,
  newParameterName,
  newStep,
  renameParameter,
  stepUses,
  stepsUsing,
} from '../../lib/edit'
import { humanize, plural } from '../../lib/format'
import { isSensitiveName } from '../../lib/sensitive'
import type { Action, Condition, Definition, Parameter, ParameterType, Scalar } from '../../lib/types'
import { Button } from '../../ui/Button'
import { Message } from '../../ui/Feedback'
import { CheckboxField, SelectField, TextField } from '../../ui/Field'
import { Icon } from '../../ui/Icon'
import { Section } from '../../ui/Page'
import { Sentence } from '../../ui/Prose'
import { ConditionEditor, SelectorEditor } from './ConditionEditor'

const STEP_KINDS: Array<{ value: string; label: string }> = [
  { value: 'navigate', label: 'Open an address' },
  { value: 'click', label: 'Click' },
  { value: 'fill', label: 'Enter text' },
  { value: 'select', label: 'Choose an option' },
  { value: 'read_text', label: 'Read text' },
  { value: 'extract', label: 'Extract a value' },
  { value: 'wait', label: 'Wait until' },
  { value: 'assert', label: 'Check that' },
  { value: 'assign', label: 'Set a value' },
  { value: 'branch', label: 'Decide where to continue' },
]

const PARAMETER_TYPES: Array<{ value: ParameterType; label: string }> = [
  { value: 'string', label: 'Text' },
  { value: 'integer', label: 'Whole number' },
  { value: 'number', label: 'Number' },
  { value: 'boolean', label: 'Yes or no' },
]

type EditorProps = {
  definition: Definition
  onChange: (definition: Definition) => void
  /** The ID identifies an existing workflow, so it can only be chosen before the first save. */
  lockId?: boolean
}

export function DefinitionEditor({ definition, onChange, lockId = false }: EditorProps) {
  return (
    <>
      <DetailsSection definition={definition} onChange={onChange} lockId={lockId} />
      <InputsSection definition={definition} onChange={onChange} />
      <StepsSection definition={definition} onChange={onChange} />
      <ConfirmationSection definition={definition} onChange={onChange} />
    </>
  )
}

function DetailsSection({ definition, onChange, lockId }: EditorProps) {
  const [outputs, setOutputs] = useState((definition.outputs || []).join(', '))
  return (
    <Section title="Details">
      <div className="form-grid">
        <TextField
          label="Name"
          value={definition.name}
          onChange={(event) => onChange({ ...definition, name: event.target.value })}
        />
        <TextField
          label="Workflow ID"
          hint={lockId ? 'Cannot change after the first save' : 'Identifies the workflow. Cannot change after saving.'}
          disabled={lockId}
          spellCheck={false}
          value={definition.id}
          onChange={(event) => onChange({ ...definition, id: event.target.value })}
        />
        <TextField
          className="wide"
          label="Purpose"
          value={definition.objective}
          onChange={(event) => onChange({ ...definition, objective: event.target.value })}
        />
        <SelectField
          label="Effect"
          value={definition.risk}
          onChange={(event) => {
            const risk = event.target.value === 'write' ? 'write' : 'read'
            onChange({ ...definition, risk, review_required: risk === 'write' || definition.review_required })
          }}
        >
          <option value="read">Reads only</option>
          <option value="write">Saves data</option>
        </SelectField>
        <TextField
          label="Outputs"
          optional
          hint="Names of read values to return, separated by commas"
          spellCheck={false}
          value={outputs}
          onChange={(event) => {
            setOutputs(event.target.value)
            const names = event.target.value.split(',').map((item) => item.trim()).filter(Boolean)
            onChange({ ...definition, outputs: names })
          }}
        />
        <CheckboxField
          className="wide"
          label="Ask for approval before every run"
          hint={definition.risk === 'write' ? 'Always on for workflows that save data' : undefined}
          disabled={definition.risk === 'write'}
          checked={definition.review_required}
          onChange={(event) => onChange({ ...definition, review_required: event.target.checked })}
        />
      </div>
    </Section>
  )
}

function InputsSection({ definition, onChange }: EditorProps) {
  const [open, setOpen] = useState<string | null>(null)
  const entries = orderedParameters(definition)
  const setEntries = (next: Array<[string, Parameter]>) =>
    onChange({ ...definition, parameters: Object.fromEntries(next) })
  return (
    <Section
      title={plural(entries.length, 'input')}
      aside={
        <Button
          size="small"
          icon="plus"
          onClick={() => {
            const name = newParameterName(definition)
            setEntries([...entries, [name, { type: 'string', required: true }]])
            setOpen(name)
          }}
        >
          Add input
        </Button>
      }
    >
      {entries.length === 0 ? (
        <p className="muted">Every run will do exactly the same thing. Add an input for values that change.</p>
      ) : (
        <div className="editor-list">
          {entries.map(([name, parameter]) => {
            const used = stepsUsing(definition, name)
            return (
              <div className="editor-item" key={name} data-open={open === name || undefined}>
                <div className="editor-row editor-row-short">
                  <button
                    type="button"
                    className="editor-toggle"
                    aria-expanded={open === name}
                    onClick={() => setOpen(open === name ? null : name)}
                  >
                    <span>
                      <strong>{humanize(name)}</strong> <code>{name}</code>
                    </span>
                    <span className="row-note">
                      {used.length ? `Used in step ${used.join(', ')}` : 'Not used by any step'}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="icon-button"
                    aria-label={`Remove input ${humanize(name)}`}
                    title={used.length ? 'Change the steps that use this input first' : 'Remove input'}
                    disabled={used.length > 0}
                    onClick={() => {
                      setEntries(entries.filter(([other]) => other !== name))
                      setOpen(null)
                    }}
                  >
                    <Icon name="close" />
                  </button>
                </div>
                {open === name && (
                  <ParameterEditor
                    name={name}
                    parameter={parameter}
                    otherNames={entries.map(([other]) => other).filter((other) => other !== name)}
                    onRename={(next) => {
                      onChange(renameParameter(definition, name, next))
                      setOpen(next)
                    }}
                    onChange={(next) =>
                      setEntries(entries.map(([other, value]) => [other, other === name ? next : value]))
                    }
                  />
                )}
              </div>
            )
          })}
        </div>
      )}
    </Section>
  )
}

function parseScalar(text: string, type: ParameterType): Scalar | undefined {
  if (text === '') return undefined
  if (type === 'boolean') return text === 'true'
  if (type === 'string') return text
  const number = Number(text)
  return text.trim() && Number.isFinite(number) ? number : text
}

function ParameterEditor({
  name,
  parameter,
  otherNames,
  onRename,
  onChange,
}: {
  name: string
  parameter: Parameter
  otherNames: string[]
  onRename: (name: string) => void
  onChange: (parameter: Parameter) => void
}) {
  const [draftName, setDraftName] = useState(name)
  const [choices, setChoices] = useState((parameter.choices || []).map(String).join(', '))
  const [defaultText, setDefaultText] = useState(parameter.default == null ? '' : String(parameter.default))
  const nameError = draftName === name ? null : checkParameterName(draftName, otherNames)

  const setLength = (key: 'min_length' | 'max_length', text: string) => {
    const next = { ...parameter }
    if (/^\d+$/.test(text)) next[key] = Number(text)
    else delete next[key]
    onChange(next)
  }
  const setDefault = (text: string) => {
    setDefaultText(text)
    const next = { ...parameter }
    const value = parseScalar(text, parameter.type)
    if (value === undefined) delete next.default
    else next.default = value
    onChange(next)
  }

  return (
    <div className="editor-fields">
      <div className="form-grid">
        <TextField
          label="Name"
          hint="Renaming updates every step that uses it"
          spellCheck={false}
          value={draftName}
          error={nameError}
          onChange={(event) => setDraftName(event.target.value)}
          onBlur={() => {
            if (draftName !== name && !nameError) onRename(draftName)
          }}
          onKeyDown={(event) => event.key === 'Enter' && event.currentTarget.blur()}
        />
        <SelectField
          label="Type"
          value={parameter.type}
          onChange={(event) => {
            setDefaultText('')
            setChoices('')
            onChange(changeParameterType(parameter, event.target.value as ParameterType))
          }}
        >
          {PARAMETER_TYPES.map((type) => (
            <option key={type.value} value={type.value}>
              {type.label}
            </option>
          ))}
        </SelectField>
        {parameter.type === 'boolean' ? (
          <SelectField label="Default" optional value={defaultText} onChange={(event) => setDefault(event.target.value)}>
            <option value="">None</option>
            <option value="true">Yes</option>
            <option value="false">No</option>
          </SelectField>
        ) : (
          <TextField
            label="Default"
            optional
            secret={isSensitiveName(name)}
            hint={isSensitiveName(name) ? 'Leave this empty. A default is stored in the workflow.' : undefined}
            value={defaultText}
            onChange={(event) => setDefault(event.target.value)}
          />
        )}
        {parameter.type !== 'boolean' && (
          <TextField
            label="Allowed values"
            optional
            hint="Separated by commas"
            value={choices}
            onChange={(event) => {
              setChoices(event.target.value)
              const list = event.target.value
                .split(',')
                .map((item) => parseScalar(item.trim(), parameter.type))
                .filter((item): item is Scalar => item !== undefined)
              const next = { ...parameter }
              if (list.length) next.choices = list
              else delete next.choices
              onChange(next)
            }}
          />
        )}
        {parameter.type === 'string' && (
          <>
            <TextField
              label="Shortest length"
              optional
              inputMode="numeric"
              value={parameter.min_length ?? ''}
              onChange={(event) => setLength('min_length', event.target.value)}
            />
            <TextField
              label="Longest length"
              optional
              inputMode="numeric"
              value={parameter.max_length ?? ''}
              onChange={(event) => setLength('max_length', event.target.value)}
            />
            <TextField
              className="wide"
              label="Format"
              optional
              hint="A regular expression the whole value must match"
              spellCheck={false}
              value={parameter.pattern ?? ''}
              onChange={(event) => {
                const next = { ...parameter }
                if (event.target.value) next.pattern = event.target.value
                else delete next.pattern
                onChange(next)
              }}
            />
          </>
        )}
        <CheckboxField
          className="wide"
          label="A value is required"
          checked={parameter.required}
          onChange={(event) => onChange({ ...parameter, required: event.target.checked })}
        />
      </div>
    </div>
  )
}

function StepsSection({ definition, onChange }: EditorProps) {
  const [open, setOpen] = useState<number | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const focusIndex = useRef<number | null>(null)
  const { actions } = definition
  const setActions = (next: Action[]) => onChange({ ...definition, actions: next })

  useEffect(() => {
    if (focusIndex.current === null) return
    const target = list.current?.querySelectorAll<HTMLElement>('.editor-toggle')[focusIndex.current]
    focusIndex.current = null
    target?.focus()
  }, [actions])

  function insertAfter(index: number) {
    const next = [...actions]
    next.splice(index + 1, 0, newStep(definition))
    setActions(next)
    setOpen(index + 1)
    focusIndex.current = index + 1
  }
  function move(index: number, offset: -1 | 1) {
    const next = [...actions]
    const [item] = next.splice(index, 1)
    next.splice(index + offset, 0, item)
    setActions(next)
    setOpen(open === index ? index + offset : null)
    focusIndex.current = index + offset
  }

  return (
    <Section title={plural(actions.length, 'step')}>
      <div className="editor-list" ref={list}>
        {actions.map((action, index) => (
          <div className="editor-item" key={index} data-open={open === index || undefined}>
            <div className="editor-row">
              <button
                type="button"
                className="editor-toggle"
                aria-expanded={open === index}
                onClick={() => setOpen(open === index ? null : index)}
              >
                <span className="track-number">{index + 1}</span>
                <span>
                  <Sentence fragments={describeAction(action)} />
                </span>
                {action.side_effect && <span className="row-note">Saves data</span>}
              </button>
              <button type="button" className="icon-button" title="Insert a step below" aria-label={`Insert a step after step ${index + 1}`} onClick={() => insertAfter(index)}>
                <Icon name="plus" />
              </button>
              <button type="button" className="icon-button" title="Move up" aria-label={`Move step ${index + 1} up`} disabled={index === 0} onClick={() => move(index, -1)}>
                <Icon name="up" />
              </button>
              <button type="button" className="icon-button" title="Move down" aria-label={`Move step ${index + 1} down`} disabled={index === actions.length - 1} onClick={() => move(index, 1)}>
                <Icon name="down" />
              </button>
              <button
                type="button"
                className="icon-button"
                title="Remove step"
                aria-label={`Remove step ${index + 1}`}
                disabled={actions.length === 1}
                onClick={() => {
                  setActions(actions.filter((_, position) => position !== index))
                  setOpen(null)
                }}
              >
                <Icon name="close" />
              </button>
            </div>
            {open === index && (
              <StepEditor
                definition={definition}
                action={action}
                index={index}
                onChange={(next) => setActions(actions.map((item, position) => (position === index ? next : item)))}
              />
            )}
          </div>
        ))}
      </div>
    </Section>
  )
}

function StepEditor({
  definition,
  action,
  index,
  onChange,
}: {
  definition: Definition
  action: Action
  index: number
  onChange: (action: Action) => void
}) {
  const inputs = Object.keys(definition.parameters || {})
  const variables = [
    ...inputs,
    ...definition.actions.slice(0, index).flatMap((item) => (item.output ? [item.output] : [])),
  ]
  const later = definition.actions.slice(index + 1)
  const category = stepCategory(action.kind)
  const interactive = category === 'click' || category === 'type' || category === 'choose'
  return (
    <div className="editor-fields">
      <div className="form-grid">
        <SelectField label="Action" value={action.kind} onChange={(event) => onChange(changeKind(action, event.target.value))}>
          {STEP_KINDS.map((kind) => (
            <option key={kind.value} value={kind.value}>
              {kind.label}
            </option>
          ))}
        </SelectField>
        <TextField
          label="Step ID"
          spellCheck={false}
          value={action.id}
          onChange={(event) => onChange({ ...action, id: event.target.value })}
        />
        {stepUses(action.kind, 'url') && (
          <TextField
            className="wide"
            label="Address"
            type="url"
            value={action.url ?? ''}
            onChange={(event) => onChange({ ...action, url: event.target.value })}
          />
        )}
        {stepUses(action.kind, 'value') && (
          <>
            <TextField
              label="Value"
              hint={'Fixed text, or an input written as ${name}'}
              spellCheck={false}
              value={action.value === null || action.value === undefined ? '' : String(action.value)}
              onChange={(event) => onChange({ ...action, value: event.target.value })}
            />
            <SelectField
              label="Use an input"
              hint="Replaces the value with the chosen input"
              value={inputs.find((name) => action.value === `\${${name}}`) ?? ''}
              onChange={(event) => onChange({ ...action, value: event.target.value ? `\${${event.target.value}}` : '' })}
            >
              <option value="">No input</option>
              {inputs.map((name) => (
                <option key={name} value={name}>
                  {humanize(name)}
                </option>
              ))}
            </SelectField>
          </>
        )}
        {stepUses(action.kind, 'output') && (
          <TextField
            label="Store as"
            spellCheck={false}
            value={action.output ?? ''}
            onChange={(event) => onChange({ ...action, output: event.target.value })}
          />
        )}
        {action.kind === 'branch' &&
          (['then', 'otherwise'] as const).map((key) => (
            <SelectField
              key={key}
              label={key === 'then' ? 'If true, continue at' : 'Otherwise, continue at'}
              value={action[key] ?? ''}
              onChange={(event) => onChange({ ...action, [key]: event.target.value || undefined })}
            >
              <option value="">Choose a later step…</option>
              {later.map((item, position) => (
                <option key={item.id} value={item.id}>
                  {`Step ${index + position + 2}, ${item.id}`}
                </option>
              ))}
            </SelectField>
          ))}
        {interactive && (
          <CheckboxField
            className="wide"
            label="This step saves data"
            hint="It needs approval, is sent once and is never repeated automatically"
            checked={Boolean(action.side_effect)}
            onChange={(event) =>
              onChange({ ...action, side_effect: event.target.checked, ...(event.target.checked ? { retries: 0 } : {}) })
            }
          />
        )}
      </div>
      {stepUses(action.kind, 'selectors') && (
        <div className="editor-group">
          <SelectorEditor
            selectors={action.selectors || []}
            onChange={(selectors) => onChange({ ...action, selectors })}
          />
        </div>
      )}
      {stepUses(action.kind, 'condition') && (
        <div className="editor-group">
          <ConditionEditor
            condition={action.condition || newCondition()}
            variables={variables}
            onChange={(condition) => onChange({ ...action, condition })}
          />
        </div>
      )}
    </div>
  )
}

function ConfirmationSection({ definition, onChange }: EditorProps) {
  const conditions = definition.postconditions || []
  const writes = definition.actions.some((action) => action.side_effect)
  const setConditions = (next: Condition[]) => onChange({ ...definition, postconditions: next })
  return (
    <Section
      title="Confirmation"
      aside={
        <Button size="small" icon="plus" onClick={() => setConditions([...conditions, newCondition()])}>
          Add check
        </Button>
      }
    >
      <p className="muted">
        Checked after the last step. A save counts as successful only if a check becomes true that was not already true
        before it.
      </p>
      {conditions.length === 0 && writes && (
        <div className="message-gap">
          <Message tone="warning">
            <p>Without a check, runs that save data end as uncertain.</p>
          </Message>
        </div>
      )}
      {conditions.map((condition, index) => (
        <div className="editor-group confirmation-item" key={index}>
          <ConditionEditor
            forConfirmation
            condition={condition}
            variables={Object.keys(definition.parameters || {})}
            onChange={(next) => setConditions(conditions.map((item, position) => (position === index ? next : item)))}
          />
          <div>
            <Button
              size="small"
              variant="danger"
              onClick={() => setConditions(conditions.filter((_, position) => position !== index))}
            >
              Remove check {index + 1}
            </Button>
          </div>
        </div>
      ))}
    </Section>
  )
}
