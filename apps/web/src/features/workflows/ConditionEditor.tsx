import { changeConditionKind } from '../../lib/edit'
import { humanize } from '../../lib/format'
import type { Condition, Selector, SelectorKind } from '../../lib/types'
import { Button } from '../../ui/Button'
import { SelectField, TextField } from '../../ui/Field'
import { Icon } from '../../ui/Icon'

const SELECTOR_KINDS: Array<{ value: SelectorKind; label: string }> = [
  { value: 'role', label: 'Role and name' },
  { value: 'label', label: 'Field label' },
  { value: 'text', label: 'Visible text' },
  { value: 'css', label: 'CSS selector' },
]

export function SelectorEditor({
  selectors,
  onChange,
}: {
  selectors: Selector[]
  onChange: (selectors: Selector[]) => void
}) {
  function update(index: number, patch: Partial<Selector>) {
    onChange(
      selectors.map((selector, position) => {
        if (position !== index) return selector
        const next = { ...selector, ...patch }
        if (next.kind === 'role') next.role = next.role ?? 'button'
        else delete next.role
        return next
      }),
    )
  }
  return (
    <div className="form-stack">
      <div>
        <h3>How to find the element</h3>
        <p className="small muted">Tried from top to bottom. Each must match exactly one element.</p>
      </div>
      {selectors.map((selector, index) => (
        <div className={selector.kind === 'role' ? 'selector-row has-role' : 'selector-row'} key={index}>
          <SelectField
            label="Find by"
            value={selector.kind}
            onChange={(event) => update(index, { kind: event.target.value as SelectorKind })}
          >
            {SELECTOR_KINDS.map((kind) => (
              <option key={kind.value} value={kind.value}>
                {kind.label}
              </option>
            ))}
          </SelectField>
          {selector.kind === 'role' && (
            <TextField
              label="Role"
              placeholder="button"
              value={selector.role ?? ''}
              onChange={(event) => update(index, { role: event.target.value })}
            />
          )}
          <TextField
            className="selector-value"
            label={selector.kind === 'css' ? 'Selector' : selector.kind === 'role' ? 'Name' : 'Text'}
            spellCheck={false}
            value={selector.value}
            onChange={(event) => update(index, { value: event.target.value })}
          />
          <button
            type="button"
            className="icon-button"
            aria-label={`Remove way ${index + 1} to find the element`}
            disabled={selectors.length === 1}
            onClick={() => onChange(selectors.filter((_, position) => position !== index))}
          >
            <Icon name="close" />
          </button>
        </div>
      ))}
      <div>
        <Button size="small" icon="plus" onClick={() => onChange([...selectors, { kind: 'css', value: '' }])}>
          Add another way
        </Button>
      </div>
    </div>
  )
}

const CONDITION_KINDS: Array<{ value: Condition['kind']; label: string }> = [
  { value: 'visible', label: 'An element is visible' },
  { value: 'text_equals', label: 'An element shows a text' },
  { value: 'url_equals', label: 'The page address is' },
  { value: 'url_template', label: 'The page address matches' },
  { value: 'variable_equals', label: 'A value equals' },
]

export function ConditionEditor({
  condition,
  variables,
  onChange,
  forConfirmation = false,
}: {
  condition: Condition
  variables: string[]
  onChange: (condition: Condition) => void
  forConfirmation?: boolean
}) {
  const kinds = forConfirmation
    ? CONDITION_KINDS.filter((kind) => kind.value !== 'variable_equals' || condition.kind === 'variable_equals')
    : CONDITION_KINDS
  const usesSelectors = condition.kind === 'visible' || condition.kind === 'text_equals'
  return (
    <div className="form-stack">
      <div className="form-grid">
        <SelectField
          label="Check that"
          value={condition.kind}
          onChange={(event) => onChange(changeConditionKind(condition, event.target.value as Condition['kind']))}
        >
          {kinds.map((kind) => (
            <option key={kind.value} value={kind.value}>
              {kind.label}
            </option>
          ))}
        </SelectField>
        {condition.kind === 'variable_equals' && (
          <SelectField
            label="Value"
            value={condition.variable ?? ''}
            onChange={(event) => onChange({ ...condition, variable: event.target.value })}
          >
            <option value="">Choose…</option>
            {variables.map((name) => (
              <option key={name} value={name}>
                {humanize(name)}
              </option>
            ))}
          </SelectField>
        )}
        {condition.kind !== 'visible' && (
          <TextField
            className={condition.kind === 'url_equals' || condition.kind === 'url_template' ? 'wide' : undefined}
            label={condition.kind.startsWith('url') ? 'Address' : condition.kind === 'text_equals' ? 'Text' : 'Expected'}
            hint={condition.kind === 'url_template' ? 'Use * for a part that changes and {int} for a number.' : undefined}
            spellCheck={false}
            value={condition.value === null || condition.value === undefined ? '' : String(condition.value)}
            onChange={(event) => onChange({ ...condition, value: event.target.value })}
          />
        )}
      </div>
      {usesSelectors && (
        <SelectorEditor
          selectors={condition.selectors || []}
          onChange={(selectors) => onChange({ ...condition, selectors })}
        />
      )}
    </div>
  )
}
