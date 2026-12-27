import type { Definition } from '../types'

export function ActionEditor({
  definition,
  onChange,
}: {
  definition: Definition
  onChange: (definition: Definition) => void
}) {
  return (
    <section className="panel editor">
      <div className="panel-heading">
        <h2>Edit graph steps</h2>
        <span className="hint">Changes are validated by the API when saved as a new version.</span>
      </div>
      {definition.actions.map((action, index) => (
        <div className="edit-row" key={action.id}>
          <span className="step-number">{index + 1}</span>
          <label>
            Action ID
            <input
              value={action.id}
              onChange={(e) => {
                const actions = definition.actions.map((item, i) =>
                  i === index ? { ...item, id: e.target.value } : item,
                )
                onChange({ ...definition, actions })
              }}
            />
          </label>
          <label>
            Kind
            <select
              value={action.kind}
              onChange={(e) => {
                const actions = definition.actions.map((item, i) =>
                  i === index ? { ...item, kind: e.target.value } : item,
                )
                onChange({ ...definition, actions })
              }}
            >
              <option>navigate</option>
              <option>click</option>
              <option>fill</option>
              <option>select</option>
              <option>read_text</option>
              <option>extract</option>
              <option>wait</option>
              <option>assert</option>
              <option>assign</option>
              <option>branch</option>
            </select>
          </label>
        </div>
      ))}
    </section>
  )
}
