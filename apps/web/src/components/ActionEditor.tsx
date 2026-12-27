import type { Action, Definition, Parameter, ParameterType, Scalar, Selector, SelectorKind } from '../types'

const ACTION_KINDS = [
  'navigate',
  'click',
  'fill',
  'select',
  'read_text',
  'extract',
  'wait',
  'assert',
  'assign',
  'branch',
] as const

const SELECTOR_KINDS: SelectorKind[] = ['role', 'label', 'text', 'css']
const PARAMETER_TYPES: ParameterType[] = ['string', 'integer', 'number', 'boolean']

function parseCommaList(raw: string): string[] {
  return raw
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

function parseScalarForType(raw: string, type: ParameterType): Scalar | undefined {
  const trimmed = raw.trim()
  if (trimmed === '') return undefined
  if (type === 'boolean') return trimmed.toLowerCase() === 'true'
  if (type === 'integer') {
    const num = Number.parseInt(trimmed, 10)
    return Number.isNaN(num) ? trimmed : num
  }
  if (type === 'number') {
    const num = Number(trimmed)
    return Number.isNaN(num) ? trimmed : num
  }
  return raw
}

function formatChoices(choices?: Scalar[] | null): string {
  return Array.isArray(choices) ? choices.map(String).join(', ') : ''
}

function nextUniqueParameterName(existing: Record<string, Parameter>): string {
  let index = Object.keys(existing).length + 1
  while (`param_${index}` in existing) index += 1
  return `param_${index}`
}

function nextUniqueActionId(actions: Action[]): string {
  const used = new Set(actions.map((item) => item.id))
  let index = actions.length + 1
  while (used.has(`step_${index}`)) index += 1
  return `step_${index}`
}

export function ActionEditor({
  definition,
  onChange,
  lockId = false,
  title = 'Edit workflow draft',
  subtitle = 'Changes are validated by the API when saved.',
}: {
  definition: Definition
  onChange: (definition: Definition) => void
  lockId?: boolean
  title?: string
  subtitle?: string
}) {
  const parameterEntries = Object.entries(definition.parameters || {})

  function updateParameters(entries: Array<[string, Parameter]>) {
    const next: Record<string, Parameter> = {}
    for (const [key, value] of entries) {
      next[key] = value
    }
    onChange({ ...definition, parameters: next })
  }

  function updateAction(index: number, patch: Partial<Action>) {
    const actions = definition.actions.map((item, i) => (i === index ? { ...item, ...patch } : item))
    onChange({ ...definition, actions })
  }

  function moveAction(index: number, direction: -1 | 1) {
    const target = index + direction
    if (target < 0 || target >= definition.actions.length) return
    const actions = [...definition.actions]
    const [item] = actions.splice(index, 1)
    actions.splice(target, 0, item)
    onChange({ ...definition, actions })
  }

  function removeAction(index: number) {
    if (definition.actions.length <= 1) return
    onChange({ ...definition, actions: definition.actions.filter((_, i) => i !== index) })
  }

  function updateSelector(actionIndex: number, selectorIndex: number, patch: Partial<Selector>) {
    const action = definition.actions[actionIndex]
    const selectors = (action.selectors || []).map((sel, i) => {
      if (i !== selectorIndex) return sel
      const updated: Selector = { ...sel, ...patch }
      if (updated.kind === 'role') {
        updated.role = updated.role || 'button'
      } else {
        delete updated.role
      }
      return updated
    })
    updateAction(actionIndex, { selectors })
  }

  function addSelector(actionIndex: number) {
    const action = definition.actions[actionIndex]
    const selectors = [...(action.selectors || []), { kind: 'css' as const, value: '' }]
    updateAction(actionIndex, { selectors })
  }

  function removeSelector(actionIndex: number, selectorIndex: number) {
    const action = definition.actions[actionIndex]
    const remaining = (action.selectors || []).filter((_, i) => i !== selectorIndex)
    updateAction(actionIndex, { selectors: remaining.length ? remaining : undefined })
  }

  return (
    <section className="panel editor">
      <div className="panel-heading">
        <div>
          <h2>{title}</h2>
          <p className="hint">{subtitle}</p>
        </div>
      </div>

      <div className="editor-section">
        <h3>Metadata &amp; risk</h3>
        <div className="editor-grid-2">
          <label>
            Workflow ID
            <input
              value={definition.id}
              disabled={lockId}
              onChange={(e) => onChange({ ...definition, id: e.target.value })}
            />
          </label>
          <label>
            Name
            <input
              value={definition.name}
              onChange={(e) => onChange({ ...definition, name: e.target.value })}
            />
          </label>
          <label className="span-2">
            Objective
            <input
              value={definition.objective}
              onChange={(e) => onChange({ ...definition, objective: e.target.value })}
            />
          </label>
          <label>
            Risk level
            <select
              value={definition.risk}
              onChange={(e) => {
                const risk = e.target.value === 'write' ? 'write' : 'read'
                onChange({
                  ...definition,
                  risk,
                  review_required: risk === 'write' ? true : definition.review_required,
                })
              }}
            >
              <option value="read">read</option>
              <option value="write">write</option>
            </select>
          </label>
          <label className="checkbox-field">
            <input
              type="checkbox"
              checked={Boolean(definition.review_required)}
              onChange={(e) => onChange({ ...definition, review_required: e.target.checked })}
            />
            <span>Review required (mandatory for write risk)</span>
          </label>
          <label className="span-2">
            Outputs (comma-separated)
            <input
              value={(definition.outputs || []).join(', ')}
              placeholder="e.g. company_name, status_text"
              onChange={(e) => onChange({ ...definition, outputs: parseCommaList(e.target.value) })}
            />
          </label>
        </div>
      </div>

      <div className="editor-section">
        <div className="section-bar">
          <h3>Parameters ({parameterEntries.length})</h3>
          <button
            type="button"
            className="secondary small-btn"
            onClick={() => {
              const name = nextUniqueParameterName(definition.parameters || {})
              updateParameters([...parameterEntries, [name, { type: 'string', required: true }]])
            }}
          >
            + Add parameter
          </button>
        </div>
        {parameterEntries.length === 0 ? (
          <p className="muted small">No parameters defined.</p>
        ) : (
          <div className="stack-list">
            {parameterEntries.map(([name, param], index) => (
              <div className="subcard" key={index}>
                <div className="param-row">
                  <label>
                    Parameter name
                    <input
                      value={name}
                      onChange={(e) => {
                        const nextName = e.target.value
                        const nextEntries = parameterEntries.map((entry, i) =>
                          i === index ? ([nextName, entry[1]] as [string, Parameter]) : entry,
                        )
                        updateParameters(nextEntries)
                      }}
                    />
                  </label>
                  <label>
                    Type
                    <select
                      value={param.type}
                      onChange={(e) => {
                        const nextType = e.target.value as ParameterType
                        const updated: Parameter = {
                          type: nextType,
                          required: param.required,
                          ...(nextType === 'string'
                            ? {
                                min_length: param.min_length ?? undefined,
                                max_length: param.max_length ?? undefined,
                                pattern: param.pattern ?? undefined,
                              }
                            : {}),
                        }
                        const nextEntries = parameterEntries.map((entry, i) =>
                          i === index ? ([entry[0], updated] as [string, Parameter]) : entry,
                        )
                        updateParameters(nextEntries)
                      }}
                    >
                      {PARAMETER_TYPES.map((typeOption) => (
                        <option key={typeOption} value={typeOption}>
                          {typeOption}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="checkbox-field">
                    <input
                      type="checkbox"
                      checked={Boolean(param.required)}
                      onChange={(e) => {
                        const nextEntries = parameterEntries.map((entry, i) =>
                          i === index
                            ? ([entry[0], { ...entry[1], required: e.target.checked }] as [string, Parameter])
                            : entry,
                        )
                        updateParameters(nextEntries)
                      }}
                    />
                    <span>Required</span>
                  </label>
                  <label>
                    Default
                    <input
                      value={param.default === undefined || param.default === null ? '' : String(param.default)}
                      placeholder="Optional"
                      onChange={(e) => {
                        const parsed = parseScalarForType(e.target.value, param.type)
                        const nextParam = { ...param }
                        if (parsed === undefined) {
                          delete nextParam.default
                        } else {
                          nextParam.default = parsed
                        }
                        const nextEntries = parameterEntries.map((entry, i) =>
                          i === index ? ([entry[0], nextParam] as [string, Parameter]) : entry,
                        )
                        updateParameters(nextEntries)
                      }}
                    />
                  </label>
                  <button
                    type="button"
                    className="secondary danger-btn small-btn"
                    aria-label={`Remove parameter ${name || index + 1}`}
                    onClick={() => updateParameters(parameterEntries.filter((_, i) => i !== index))}
                  >
                    Remove
                  </button>
                </div>
                {param.type === 'string' && (
                  <div className="param-constraints">
                    <label>
                      Min length
                      <input
                        type="number"
                        min={0}
                        value={param.min_length ?? ''}
                        onChange={(e) => {
                          const val = e.target.value === '' ? undefined : Number.parseInt(e.target.value, 10)
                          const nextParam = { ...param }
                          if (val === undefined || Number.isNaN(val)) delete nextParam.min_length
                          else nextParam.min_length = val
                          updateParameters(
                            parameterEntries.map((entry, i) =>
                              i === index ? ([entry[0], nextParam] as [string, Parameter]) : entry,
                            ),
                          )
                        }}
                      />
                    </label>
                    <label>
                      Max length
                      <input
                        type="number"
                        min={0}
                        value={param.max_length ?? ''}
                        onChange={(e) => {
                          const val = e.target.value === '' ? undefined : Number.parseInt(e.target.value, 10)
                          const nextParam = { ...param }
                          if (val === undefined || Number.isNaN(val)) delete nextParam.max_length
                          else nextParam.max_length = val
                          updateParameters(
                            parameterEntries.map((entry, i) =>
                              i === index ? ([entry[0], nextParam] as [string, Parameter]) : entry,
                            ),
                          )
                        }}
                      />
                    </label>
                    <label>
                      Pattern
                      <input
                        value={param.pattern ?? ''}
                        onChange={(e) => {
                          const nextParam = { ...param }
                          if (!e.target.value) delete nextParam.pattern
                          else nextParam.pattern = e.target.value
                          updateParameters(
                            parameterEntries.map((entry, i) =>
                              i === index ? ([entry[0], nextParam] as [string, Parameter]) : entry,
                            ),
                          )
                        }}
                      />
                    </label>
                    <label>
                      Choices (comma-separated)
                      <input
                        value={formatChoices(param.choices)}
                        onChange={(e) => {
                          const list = parseCommaList(e.target.value)
                          const nextParam = { ...param }
                          if (list.length === 0) delete nextParam.choices
                          else nextParam.choices = list
                          updateParameters(
                            parameterEntries.map((entry, i) =>
                              i === index ? ([entry[0], nextParam] as [string, Parameter]) : entry,
                            ),
                          )
                        }}
                      />
                    </label>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="editor-section">
        <div className="section-bar">
          <h3>Steps ({definition.actions.length})</h3>
          <button
            type="button"
            className="secondary small-btn"
            onClick={() => {
              const id = nextUniqueActionId(definition.actions)
              onChange({
                ...definition,
                actions: [...definition.actions, { id, kind: 'click', selectors: [{ kind: 'css', value: '' }] }],
              })
            }}
          >
            + Add step
          </button>
        </div>
        <div className="stack-list">
          {definition.actions.map((action, index) => (
            <div className="subcard" key={`${index}`}>
              <div className="step-header">
                <div className="step-title">
                  <span className="step-number">{index + 1}</span>
                  <strong>{action.id || `Step ${index + 1}`}</strong>
                </div>
                <div className="button-row">
                  <button
                    type="button"
                    className="secondary small-btn"
                    disabled={index === 0}
                    aria-label={`Move step ${index + 1} up`}
                    onClick={() => moveAction(index, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    className="secondary small-btn"
                    disabled={index === definition.actions.length - 1}
                    aria-label={`Move step ${index + 1} down`}
                    onClick={() => moveAction(index, 1)}
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    className="secondary danger-btn small-btn"
                    disabled={definition.actions.length <= 1}
                    aria-label={`Remove step ${action.id || index + 1}`}
                    onClick={() => removeAction(index)}
                  >
                    Remove
                  </button>
                </div>
              </div>

              <div className="edit-row">
                <label>
                  Action ID
                  <input
                    value={action.id}
                    onChange={(e) => updateAction(index, { id: e.target.value })}
                  />
                </label>
                <label>
                  Kind
                  <select
                    value={action.kind}
                    onChange={(e) => updateAction(index, { kind: e.target.value })}
                  >
                    {ACTION_KINDS.map((kindOption) => (
                      <option key={kindOption} value={kindOption}>
                        {kindOption}
                      </option>
                    ))}
                  </select>
                </label>
                {(action.kind === 'navigate' || action.url !== undefined) && (
                  <label>
                    URL
                    <input
                      value={action.url ?? ''}
                      placeholder="https://..."
                      onChange={(e) => updateAction(index, { url: e.target.value || undefined })}
                    />
                  </label>
                )}
                {(['fill', 'select', 'assign'].includes(action.kind) || action.value !== undefined) && (
                  <label>
                    Value
                    <input
                      value={action.value === undefined || action.value === null ? '' : String(action.value)}
                      placeholder="Literal or ${parameter}"
                      onChange={(e) =>
                        updateAction(index, { value: e.target.value === '' ? undefined : e.target.value })
                      }
                    />
                  </label>
                )}
                {(['read_text', 'extract', 'assign'].includes(action.kind) || action.output !== undefined) && (
                  <label>
                    Output variable
                    <input
                      value={action.output ?? ''}
                      onChange={(e) => updateAction(index, { output: e.target.value || undefined })}
                    />
                  </label>
                )}
                {action.kind === 'branch' && (
                  <>
                    <label>
                      Then step ID
                      <input
                        value={action.then ?? ''}
                        onChange={(e) => updateAction(index, { then: e.target.value || undefined })}
                      />
                    </label>
                    <label>
                      Otherwise step ID
                      <input
                        value={action.otherwise ?? ''}
                        onChange={(e) => updateAction(index, { otherwise: e.target.value || undefined })}
                      />
                    </label>
                  </>
                )}
                <label className="checkbox-field">
                  <input
                    type="checkbox"
                    checked={Boolean(action.side_effect)}
                    onChange={(e) => updateAction(index, { side_effect: e.target.checked })}
                  />
                  <span>Side effect</span>
                </label>
              </div>

              <div className="selectors-box">
                <div className="section-bar">
                  <span className="hint">Selectors ({(action.selectors || []).length})</span>
                  <button
                    type="button"
                    className="secondary small-btn"
                    onClick={() => addSelector(index)}
                  >
                    + Add selector
                  </button>
                </div>
                {(action.selectors || []).map((sel, selIndex) => (
                  <div className="selector-row" key={`${index}-sel-${selIndex}`}>
                    <label>
                      Selector kind
                      <select
                        value={sel.kind}
                        onChange={(e) =>
                          updateSelector(index, selIndex, { kind: e.target.value as SelectorKind })
                        }
                      >
                        {SELECTOR_KINDS.map((kindOption) => (
                          <option key={kindOption} value={kindOption}>
                            {kindOption}
                          </option>
                        ))}
                      </select>
                    </label>
                    {sel.kind === 'role' && (
                      <label>
                        ARIA role
                        <input
                          value={sel.role ?? ''}
                          placeholder="button, link, textbox…"
                          onChange={(e) => updateSelector(index, selIndex, { role: e.target.value })}
                        />
                      </label>
                    )}
                    <label className="selector-value">
                      Selector value
                      <input
                        value={sel.value}
                        placeholder={sel.kind === 'css' ? '#submit' : 'Exact accessible text'}
                        onChange={(e) => updateSelector(index, selIndex, { value: e.target.value })}
                      />
                    </label>
                    <button
                      type="button"
                      className="secondary danger-btn small-btn"
                      aria-label={`Remove selector ${selIndex + 1} on step ${action.id || index + 1}`}
                      onClick={() => removeSelector(index, selIndex)}
                    >
                      Remove
                    </button>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}
