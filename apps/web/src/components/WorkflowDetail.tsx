import { useEffect, useState } from 'react'
import { api, apiMessage, formatDate } from '../api'
import type { Credentials, Execution, Workflow } from '../types'
import { ActionEditor } from './ActionEditor'
import { ErrorBox } from './EmptyState'

type WorkflowDetailProps = {
  workflow: Workflow
  credentials: Credentials
  onBack: () => void
  onSaved: () => void
  onExecution: (execution: Execution) => void
}

function defaultInputs(workflow: Workflow): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(workflow.definition.parameters || {})
      .filter(([, value]) => value.default !== undefined)
      .map(([name, value]) => [name, value.default]),
  )
}

export function WorkflowDetail({ workflow, credentials, onBack, onSaved, onExecution }: WorkflowDetailProps) {
  const [versions, setVersions] = useState<Workflow[]>([workflow])
  const [current, setCurrent] = useState(workflow)
  const [inputValues, setInputValues] = useState<Record<string, unknown>>(() => defaultInputs(workflow))
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirmingWrite, setConfirmingWrite] = useState(false)
  const parameters = Object.entries(current.definition.parameters || {})

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      const all = await fetchVersions(credentials, current.id, workflow.version)
      if (!cancelled && all.length) setVersions(all)
    })()
    return () => {
      cancelled = true
    }
  }, [credentials, current.id, workflow.version])

  async function launch(approved: boolean) {
    setBusy(true)
    setError(null)
    try {
      const response = await api(
        `/v1/workflows/${encodeURIComponent(current.id)}/versions/${current.version}/executions`,
        credentials,
        { method: 'POST', body: JSON.stringify({ inputs: inputValues, approved }) },
      )
      const body = await response.json()
      if (!response.ok) throw new Error(apiMessage(body, response.status))
      setConfirmingWrite(false)
      onExecution(body)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Execution could not be queued')
    } finally {
      setBusy(false)
    }
  }

  function requestExecution() {
    setError(null)
    if (current.definition.risk === 'write') {
      setConfirmingWrite(true)
      return
    }
    void launch(false)
  }

  async function saveVersion() {
    setBusy(true)
    setError(null)
    try {
      const response = await api('/v1/recordings', credentials, {
        method: 'POST',
        body: JSON.stringify({ workflow: current.definition }),
      })
      const body = await response.json()
      if (!response.ok) throw new Error(apiMessage(body, response.status))
      onSaved()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Workflow version could not be saved')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button className="back" onClick={onBack}>
        ← All workflows
      </button>
      <div className="detail-heading">
        <div>
          <div className="eyebrow">Workflow · {current.id}</div>
          <h1>{current.definition.name}</h1>
          <p className="muted">{current.definition.objective}</p>
        </div>
        <div className="button-row">
          <button className="secondary" onClick={saveVersion} disabled={busy}>
            Save version
          </button>
          <button className="primary" onClick={requestExecution} disabled={busy || confirmingWrite}>
            {busy && !confirmingWrite ? 'Working…' : 'Run workflow'}
          </button>
        </div>
      </div>
      {error && <ErrorBox text={error} />}
      {confirmingWrite && (
        <section className="confirm-panel" role="alertdialog" aria-label="Confirm write workflow execution">
          <div>
            <strong>Confirm write workflow</strong>
            <p className="muted">
              This workflow is marked <code>write</code> risk and may change data in external systems. Confirm to
              queue one approved execution.
            </p>
          </div>
          <div className="button-row">
            <button className="secondary" onClick={() => setConfirmingWrite(false)} disabled={busy}>
              Cancel
            </button>
            <button className="primary" onClick={() => void launch(true)} disabled={busy}>
              {busy ? 'Queueing…' : 'Approve and run'}
            </button>
          </div>
        </section>
      )}
      <div className="version-bar">
        <label>
          Version
          <select
            value={current.version}
            onChange={(e) => {
              const next = versions.find((item) => item.version === Number(e.target.value))
              if (next) {
                setCurrent(next)
                setInputValues(defaultInputs(next))
                setConfirmingWrite(false)
              }
            }}
          >
            {[...versions]
              .sort((a, b) => b.version - a.version)
              .map((item) => (
                <option key={item.version} value={item.version}>
                  v{item.version} · {formatDate(item.created_at)}
                </option>
              ))}
          </select>
        </label>
        <span className={current.definition.risk === 'write' ? 'badge write' : 'badge'}>
          {current.definition.risk} risk
        </span>
      </div>
      <div className="detail-columns">
        <section className="panel">
          <div className="panel-heading">
            <h2>
              Workflow graph <span className="count">{current.definition.actions.length} steps</span>
            </h2>
            <span className="hint">Select a step to edit</span>
          </div>
          <div className="graph">
            {current.definition.actions.map((action, index) => (
              <div className="graph-step" key={action.id}>
                <span className="step-number">{index + 1}</span>
                <div className="graph-node">
                  <strong>{action.kind}</strong>
                  <code>{action.id}</code>
                  {action.url && <span>{action.url}</span>}
                  {action.output && (
                    <span>
                      outputs <code>{action.output}</code>
                    </span>
                  )}
                </div>
                {index < current.definition.actions.length - 1 && <div className="connector">↓</div>}
              </div>
            ))}
          </div>
        </section>
        <section className="panel">
          <h2>Definition</h2>
          <dl className="details">
            <dt>Version</dt>
            <dd>v{current.version}</dd>
            <dt>Created</dt>
            <dd>{formatDate(current.created_at)}</dd>
            <dt>Parameters</dt>
            <dd>
              {parameters.length ? (
                parameters.map(([name, value]) => (
                  <label className="parameter-input" key={name}>
                    <span>
                      <code>{name}</code>
                      {value.required ? ' · required' : ''}
                    </span>
                    <input
                      type={
                        value.type === 'boolean'
                          ? 'checkbox'
                          : value.type === 'integer' || value.type === 'number'
                            ? 'number'
                            : 'text'
                      }
                      checked={value.type === 'boolean' ? Boolean(inputValues[name]) : undefined}
                      value={value.type === 'boolean' ? undefined : String(inputValues[name] ?? '')}
                      onChange={(event) => {
                        const raw = value.type === 'boolean' ? event.target.checked : event.target.value
                        const parsed =
                          value.type === 'integer'
                            ? raw === ''
                              ? ''
                              : Number.parseInt(String(raw), 10)
                            : value.type === 'number'
                              ? raw === ''
                                ? ''
                                : Number(raw)
                              : raw
                        setInputValues({ ...inputValues, [name]: parsed })
                      }}
                    />
                  </label>
                ))
              ) : (
                <span className="muted">No inputs</span>
              )}
            </dd>
            <dt>Evidence declared</dt>
            <dd>
              {current.definition.evidence?.length ? (
                current.definition.evidence.map((item) => (
                  <span className="evidence" key={item}>
                    {item}
                  </span>
                ))
              ) : (
                <span className="muted">No evidence declared</span>
              )}
            </dd>
          </dl>
        </section>
      </div>
      <ActionEditor
        definition={current.definition}
        onChange={(definition) => setCurrent({ ...current, definition })}
      />
    </>
  )
}

async function fetchVersions(credentials: Credentials, id: string, maxVersion: number) {
  const result: Workflow[] = []
  for (let version = 1; version <= maxVersion; version += 1) {
    const response = await api(`/v1/workflows/${encodeURIComponent(id)}/versions/${version}`, credentials)
    if (response.ok) result.push(await response.json())
  }
  return result
}
