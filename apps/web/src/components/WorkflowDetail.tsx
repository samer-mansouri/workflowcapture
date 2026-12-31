import { useEffect, useState } from 'react'
import { api, apiJson, errorInfo, formatDate, formatDateTime, parseApiError, type ValidationDetail } from '../api'
import type { Credentials, Execution, KnowledgeStatus, Parameter, Workflow } from '../types'
import { ActionEditor } from './ActionEditor'
import { ErrorBox, LoadingState } from './EmptyState'
import { VersionCompare } from './VersionCompare'

type WorkflowDetailProps = {
  workflow: Workflow
  credentials: Credentials
  onBack: () => void
  onSaved: () => void
  onExecution: (execution: Execution) => void
  onUnauthorized?: () => void
}

function defaultInputs(workflow: Workflow): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(workflow.definition.parameters || {})
      .filter(([, value]) => value.default !== undefined && value.default !== null)
      .map(([name, value]) => [name, value.default]),
  )
}

// Names whose values must not be shown on screen while they are typed.
const SENSITIVE_NAME = /pass(?:word|wd)?|secret|token|credential|api[_-]?key|private[_-]?key|(?:^|[_-])(?:pin|otp|cvv|cvc)(?:$|[_-])/i

function parseParameterInput(raw: string | boolean, param: Parameter): unknown {
  if (param.type === 'boolean') return Boolean(raw)
  const str = String(raw)
  if (str === '') return ''
  if (param.type === 'integer') {
    const parsed = Number.parseInt(str, 10)
    return Number.isNaN(parsed) ? str : parsed
  }
  if (param.type === 'number') {
    const parsed = Number(str)
    return Number.isNaN(parsed) ? str : parsed
  }
  return str
}

export function WorkflowDetail({
  workflow,
  credentials,
  onBack,
  onSaved,
  onExecution,
  onUnauthorized,
}: WorkflowDetailProps) {
  const [versions, setVersions] = useState<Workflow[]>([workflow])
  const [loadingVersions, setLoadingVersions] = useState(false)
  const [current, setCurrent] = useState<Workflow>(workflow)
  const [tab, setTab] = useState<'overview' | 'compare'>('overview')
  const [inputValues, setInputValues] = useState<Record<string, unknown>>(() => defaultInputs(workflow))
  const [timeoutSeconds, setTimeoutSeconds] = useState<number>(300)
  const [error, setError] = useState<{
    message: string
    category: ReturnType<typeof errorInfo>['category']
    validationErrors: ValidationDetail[]
  } | null>(null)
  const [savedNotice, setSavedNotice] = useState<{ version: number; knowledge?: KnowledgeStatus } | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirmingWrite, setConfirmingWrite] = useState(false)

  const parameters = Object.entries(current.definition.parameters || {})

  useEffect(() => {
    setCurrent(workflow)
    setInputValues(defaultInputs(workflow))
    setVersions([workflow])
    setSavedNotice(null)
    setError(null)
  }, [workflow])

  useEffect(() => {
    let cancelled = false
    setLoadingVersions(true)
    ;(async () => {
      try {
        const response = await api(
          `/v1/workflows/${encodeURIComponent(workflow.id)}/versions`,
          credentials,
        )
        if (!response.ok) return
        const body = (await response.json()) as { items?: Workflow[] } | Workflow
        const list = Array.isArray((body as { items?: Workflow[] }).items)
          ? (body as { items: Workflow[] }).items
          : (body as Workflow).version
            ? [body as Workflow]
            : []
        if (!cancelled && list.length > 0) {
          setVersions(list)
        }
      } catch {
        // Keep current version when versions endpoint is unavailable
      } finally {
        if (!cancelled) setLoadingVersions(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [credentials, workflow.id, workflow.version])

  async function launch(approved: boolean) {
    setBusy(true)
    setError(null)
    try {
      const cleanedInputs: Record<string, unknown> = {}
      for (const [key, val] of Object.entries(inputValues)) {
        if (val !== '' && val !== undefined) cleanedInputs[key] = val
      }
      const response = await api(
        `/v1/workflows/${encodeURIComponent(current.id)}/versions/${current.version}/executions`,
        credentials,
        {
          method: 'POST',
          body: JSON.stringify({
            inputs: cleanedInputs,
            approved,
            timeout_seconds: timeoutSeconds,
          }),
        },
      )
      const body = await response.json()
      if (!response.ok) throw parseApiError(body, response.status)
      setConfirmingWrite(false)
      onExecution(body as Execution)
    } catch (cause) {
      const info = errorInfo(cause, 'Execution could not be queued')
      setError(info)
    } finally {
      setBusy(false)
    }
  }

  function requestExecution() {
    setError(null)
    if (current.definition.risk === 'write' || current.definition.review_required) {
      setConfirmingWrite(true)
      return
    }
    void launch(false)
  }

  async function saveVersion() {
    setBusy(true)
    setError(null)
    setSavedNotice(null)
    try {
      const saved = await apiJson<Workflow>(
        `/v1/workflows/${encodeURIComponent(current.id)}/versions`,
        credentials,
        {
          method: 'POST',
          body: JSON.stringify({ workflow: current.definition }),
        },
      )
      setSavedNotice({ version: saved.version, knowledge: saved.knowledge })
      const refreshed = await apiJson<{ items: Workflow[] }>(
        `/v1/workflows/${encodeURIComponent(current.id)}/versions`,
        credentials,
      ).catch(() => ({ items: [...versions, saved] }))
      setVersions(refreshed.items)
      setCurrent(saved)
      setInputValues(defaultInputs(saved))
      onSaved()
    } catch (cause) {
      const info = errorInfo(cause, 'Workflow version could not be saved')
      setError(info)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button type="button" className="back" onClick={onBack}>
        ← All workflows
      </button>
      <div className="detail-heading">
        <div>
          <div className="eyebrow">Workflow · {current.id}</div>
          <h1>{current.definition.name}</h1>
          <p className="muted">{current.definition.objective}</p>
        </div>
        <div className="button-row">
          <button type="button" className="secondary" onClick={saveVersion} disabled={busy}>
            Save new version
          </button>
          <button
            type="button"
            className="primary"
            onClick={requestExecution}
            disabled={busy || confirmingWrite}
          >
            {busy && !confirmingWrite ? 'Working…' : 'Run workflow'}
          </button>
        </div>
      </div>

      {error && (
        <ErrorBox
          text={error.message}
          category={error.category}
          validationErrors={error.validationErrors}
          action={
            error.category === 'unauthorized' && onUnauthorized ? (
              <button type="button" className="secondary small-btn" onClick={onUnauthorized}>
                Update credentials
              </button>
            ) : undefined
          }
        />
      )}

      {savedNotice && (
        <div className="success" role="status">
          Saved version v{savedNotice.version}.
          {savedNotice.knowledge && (
            <span>
              {' '}
              Knowledge index: <strong>{savedNotice.knowledge.status}</strong>
              {savedNotice.knowledge.error ? ` (${savedNotice.knowledge.error})` : ''}
            </span>
          )}
        </div>
      )}

      {confirmingWrite && (
        <section className="confirm-panel" role="alertdialog" aria-label="Confirm write workflow execution">
          <div>
            <strong>Confirm write workflow</strong>
            <p className="muted">
              This workflow is marked <code>{current.definition.risk}</code> risk
              {current.definition.review_required ? ' with review required' : ''} and may change data in external
              systems. Confirm to queue one approved execution.
            </p>
          </div>
          <div className="button-row">
            <button type="button" className="secondary" onClick={() => setConfirmingWrite(false)} disabled={busy}>
              Cancel
            </button>
            <button type="button" className="primary" onClick={() => void launch(true)} disabled={busy}>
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
        <div className="segmented" role="tablist" aria-label="Workflow views">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'overview'}
            className={tab === 'overview' ? 'tab-btn active' : 'tab-btn'}
            onClick={() => setTab('overview')}
          >
            Overview &amp; edit
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'compare'}
            className={tab === 'compare' ? 'tab-btn active' : 'tab-btn'}
            onClick={() => setTab('compare')}
          >
            Compare versions ({versions.length})
          </button>
        </div>
      </div>

      {loadingVersions && versions.length <= 1 && <LoadingState label="Loading version history…" />}

      {tab === 'compare' ? (
        <VersionCompare versions={versions} />
      ) : (
        <>
          <div className="detail-columns">
            <section className="panel">
              <div className="panel-heading">
                <h2>
                  Workflow graph <span className="count">{current.definition.actions.length} steps</span>
                </h2>
                <span className="hint">Ordered execution steps</span>
              </div>
              <div className="graph">
                {current.definition.actions.map((action, index) => (
                  <div className="graph-step" key={`${action.id}-${index}`}>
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
                      {action.selectors && action.selectors.length > 0 && (
                        <span className="hint">
                          {action.selectors.length} selector{action.selectors.length === 1 ? '' : 's'}
                        </span>
                      )}
                    </div>
                    {index < current.definition.actions.length - 1 && <div className="connector">↓</div>}
                  </div>
                ))}
              </div>
            </section>

            <section className="panel">
              <h2>Run parameters</h2>
              <dl className="details">
                <dt>Version</dt>
                <dd>
                  v{current.version} · {formatDateTime(current.created_at)}
                </dd>
                <dt>Parameters</dt>
                <dd>
                  {parameters.length ? (
                    parameters.map(([name, value]) => (
                      <label className="parameter-input" key={name}>
                        <span>
                          <code>{name}</code> ({value.type})
                          {value.required ? ' · required' : ' · optional'}
                          {value.min_length != null ? ` · min ${value.min_length}` : ''}
                          {value.max_length != null ? ` · max ${value.max_length}` : ''}
                          {value.pattern ? ` · pattern ${value.pattern}` : ''}
                        </span>
                        {Array.isArray(value.choices) && value.choices.length > 0 ? (
                          <select
                            value={String(inputValues[name] ?? '')}
                            onChange={(event) =>
                              setInputValues({
                                ...inputValues,
                                [name]: parseParameterInput(event.target.value, value),
                              })
                            }
                          >
                            <option value="">Select value…</option>
                            {value.choices.map((choice) => (
                              <option key={String(choice)} value={String(choice)}>
                                {String(choice)}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            type={
                              value.type === 'boolean'
                                ? 'checkbox'
                                : value.type === 'integer' || value.type === 'number'
                                  ? 'number'
                                  : SENSITIVE_NAME.test(name)
                                    ? 'password'
                                    : 'text'
                            }
                            autoComplete={SENSITIVE_NAME.test(name) ? 'off' : undefined}
                            step={value.type === 'integer' ? 1 : value.type === 'number' ? 'any' : undefined}
                            checked={value.type === 'boolean' ? Boolean(inputValues[name]) : undefined}
                            value={value.type === 'boolean' ? undefined : String(inputValues[name] ?? '')}
                            onChange={(event) => {
                              const raw =
                                value.type === 'boolean' ? event.target.checked : event.target.value
                              setInputValues({
                                ...inputValues,
                                [name]: parseParameterInput(raw, value),
                              })
                            }}
                          />
                        )}
                      </label>
                    ))
                  ) : (
                    <span className="muted">No inputs required</span>
                  )}
                  <label className="parameter-input">
                    <span>Timeout (seconds, 1–300)</span>
                    <input
                      type="number"
                      min={1}
                      max={300}
                      value={timeoutSeconds}
                      onChange={(e) => {
                        const val = Number.parseInt(e.target.value, 10)
                        setTimeoutSeconds(Number.isNaN(val) ? 300 : val)
                      }}
                    />
                  </label>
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
            lockId
            title="Edit workflow version"
            subtitle="Changes are validated by the API when saved as the next version."
            onChange={(definition) => setCurrent({ ...current, definition })}
          />
        </>
      )}
    </>
  )
}
