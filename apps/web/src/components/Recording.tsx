import { useEffect, useState } from 'react'
import { apiJson, errorInfo, formatDateTime, type ValidationDetail } from '../api'
import type {
  CompileRequest,
  CompileResponse,
  Credentials,
  Definition,
  RawRecording,
  RawRecordingPayload,
  Workflow,
} from '../types'
import { ActionEditor } from './ActionEditor'
import { EmptyState, ErrorBox, LoadingState } from './EmptyState'

type RecordingProps = {
  credentials: Credentials
  onSaved: (workflow: Workflow) => void
  onUnauthorized?: () => void
}

function parseExtensionImport(rawText: string): { name?: string; recording: RawRecordingPayload } {
  const parsed = JSON.parse(rawText) as unknown
  if (!parsed || typeof parsed !== 'object') {
    throw new Error('Recording JSON must be an object')
  }
  const obj = parsed as { name?: unknown; recording?: unknown; version?: unknown; id?: unknown; events?: unknown }
  if (obj.recording && typeof obj.recording === 'object') {
    return {
      name: typeof obj.name === 'string' ? obj.name : undefined,
      recording: obj.recording as RawRecordingPayload,
    }
  }
  return { recording: obj as RawRecordingPayload }
}

function formatSelector(selector: { kind: string; value: string; role?: string | null }) {
  return selector.role ? `${selector.kind}(${selector.role}): ${selector.value}` : `${selector.kind}: ${selector.value}`
}

export function Recording({ credentials, onSaved, onUnauthorized }: RecordingProps) {
  const [rawList, setRawList] = useState<RawRecording[]>([])
  const [loadingList, setLoadingList] = useState(false)
  const [listError, setListError] = useState<ReturnType<typeof errorInfo> | null>(null)

  const [nameInput, setNameInput] = useState('')
  const [jsonInput, setJsonInput] = useState('')
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState<{
    message: string
    category: ReturnType<typeof errorInfo>['category']
    validationErrors: ValidationDetail[]
  } | null>(null)

  const [selectedRaw, setSelectedRaw] = useState<RawRecording | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)

  const [compileModel, setCompileModel] = useState('')
  const [useRetrieval, setUseRetrieval] = useState(true)
  const [retrievalQuery, setRetrievalQuery] = useState('')
  const [retrievalLimit, setRetrievalLimit] = useState(5)
  const [compiling, setCompiling] = useState(false)
  const [compileError, setCompileError] = useState<ReturnType<typeof errorInfo> | null>(null)
  const [compiled, setCompiled] = useState<CompileResponse | null>(null)
  const [draft, setDraft] = useState<Definition | null>(null)

  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<ReturnType<typeof errorInfo> | null>(null)
  const [savedResult, setSavedResult] = useState<Workflow | null>(null)

  async function loadRecordings() {
    setLoadingList(true)
    setListError(null)
    try {
      const res = await apiJson<{ items: RawRecording[] }>('/v1/recordings/raw?limit=50', credentials)
      setRawList(res.items || [])
    } catch (cause) {
      setListError(errorInfo(cause, 'Could not load raw recordings'))
    } finally {
      setLoadingList(false)
    }
  }

  useEffect(() => {
    void loadRecordings()
  }, [credentials])

  async function handleFileUpload(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    if (!file) return
    const text = await file.text()
    setJsonInput(text)
    if (!nameInput.trim()) {
      setNameInput(file.name.replace(/\.json$/i, ''))
    }
  }

  async function submitImport(event: React.FormEvent) {
    event.preventDefault()
    const form = event.currentTarget as HTMLFormElement
    setImportError(null)
    let payload: { name?: string; recording: RawRecordingPayload }
    try {
      payload = parseExtensionImport(jsonInput)
    } catch (cause) {
      setImportError({
        message: cause instanceof Error ? cause.message : 'Enter valid JSON before importing',
        category: 'validation',
        validationErrors: [],
      })
      return
    }
    const finalName = nameInput.trim() || payload.name
    setImporting(true)
    try {
      const created = await apiJson<RawRecording>('/v1/recordings/raw', credentials, {
        method: 'POST',
        body: JSON.stringify({
          ...(finalName ? { name: finalName } : {}),
          recording: payload.recording,
        }),
      })
      // The pasted original may hold secrets; keep only the server-redacted copy on screen.
      setJsonInput('')
      setNameInput('')
      form.reset()
      setSelectedRaw(created)
      setCompiled(null)
      setDraft(null)
      setCompileError(null)
      setSaveError(null)
      setSavedResult(null)
      setRawList((prev) => [created, ...prev.filter((item) => item.id !== created.id)])
    } catch (cause) {
      setImportError(errorInfo(cause, 'Recording import failed'))
    } finally {
      setImporting(false)
    }
  }

  async function selectRecording(recordingId: string) {
    setLoadingDetail(true)
    setCompileError(null)
    setCompiled(null)
    setDraft(null)
    setSaveError(null)
    setSavedResult(null)
    try {
      const detail = await apiJson<RawRecording>(
        `/v1/recordings/raw/${encodeURIComponent(recordingId)}`,
        credentials,
      )
      setSelectedRaw(detail)
    } catch (cause) {
      setImportError(errorInfo(cause, 'Could not load raw recording'))
    } finally {
      setLoadingDetail(false)
    }
  }

  async function compileSelected() {
    if (!selectedRaw) return
    setCompiling(true)
    setCompileError(null)
    setSaveError(null)
    setSavedResult(null)
    try {
      const requestBody: CompileRequest = {
        ...(compileModel.trim() ? { model: compileModel.trim() } : {}),
        use_retrieval: useRetrieval,
        ...(useRetrieval && retrievalQuery.trim() ? { retrieval_query: retrievalQuery.trim() } : {}),
        ...(useRetrieval ? { retrieval_limit: retrievalLimit } : {}),
      }
      const res = await apiJson<CompileResponse>(
        `/v1/recordings/${encodeURIComponent(selectedRaw.id)}/compile`,
        credentials,
        { method: 'POST', body: JSON.stringify(requestBody) },
      )
      setCompiled(res)
      setDraft(res.definition)
    } catch (cause) {
      setCompileError(errorInfo(cause, 'Compilation failed'))
    } finally {
      setCompiling(false)
    }
  }

  async function saveDraft() {
    if (!draft) return
    setSaving(true)
    setSaveError(null)
    try {
      const explanations = Object.fromEntries(
        (compiled?.decisions || [])
          .filter((item): item is { action_id: string; explanation: string; evidence: string[] } => Boolean(item.action_id))
          .map((item) => [item.action_id, item.explanation]),
      )
      const saved = await apiJson<Workflow>('/v1/recordings', credentials, {
        method: 'POST',
        body: JSON.stringify({
          workflow: draft,
          ...(Object.keys(explanations).length ? { explanations } : {}),
        }),
      })
      setSavedResult(saved)
      onSaved(saved)
    } catch (cause) {
      setSaveError(errorInfo(cause, 'Workflow could not be saved'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Recording lifecycle</div>
          <h1>Recordings &amp; compiler</h1>
          <p className="muted">
            Import an exported browser extension recording, inspect API-redacted events, compile with the LLM, and
            review the draft before saving.
          </p>
        </div>
      </div>

      <div className="recording-layout">
        <section className="panel">
          <h2>1. Import extension recording</h2>
          <p className="hint">
            Accepts browser extension JSON (<code>{'{ version: "1", id, events }'}</code>). Sensitive fields are
            redacted server-side before persistence.
          </p>
          <form className="stack-form" onSubmit={submitImport}>
            <label>
              Upload exported JSON file
              <input type="file" accept=".json,application/json" onChange={handleFileUpload} />
            </label>
            <label>
              Recording name (optional)
              <input
                value={nameInput}
                onChange={(e) => setNameInput(e.target.value)}
                placeholder="Update company contact"
                maxLength={256}
              />
            </label>
            <label>
              Exported recording JSON
              <textarea
                required
                value={jsonInput}
                onChange={(e) => setJsonInput(e.target.value)}
                spellCheck={false}
                placeholder='{"version":"1","id":"rec-1","events":[...]}'
              />
            </label>
            {importError && (
              <ErrorBox
                text={importError.message}
                category={importError.category}
                validationErrors={importError.validationErrors}
                action={
                  importError.category === 'unauthorized' && onUnauthorized ? (
                    <button type="button" className="secondary small-btn" onClick={onUnauthorized}>
                      Update credentials
                    </button>
                  ) : undefined
                }
              />
            )}
            <div className="form-actions">
              <button type="submit" className="primary" disabled={importing}>
                {importing ? 'Importing & redacting…' : 'Import recording'}
              </button>
            </div>
          </form>
        </section>

        <section className="panel">
          <div className="panel-heading">
            <h2>Persisted raw recordings</h2>
            <button type="button" className="secondary small-btn" onClick={() => void loadRecordings()}>
              Refresh
            </button>
          </div>
          {listError ? (
            <ErrorBox
              text={listError.message}
              category={listError.category}
              action={
                listError.category === 'unauthorized' && onUnauthorized ? (
                  <button type="button" className="secondary small-btn" onClick={onUnauthorized}>
                    Update credentials
                  </button>
                ) : (
                  <button type="button" className="secondary small-btn" onClick={() => void loadRecordings()}>
                    Retry
                  </button>
                )
              }
            />
          ) : loadingList ? (
            <LoadingState label="Loading raw recordings…" />
          ) : rawList.length === 0 ? (
            <EmptyState
              title="No raw recordings yet"
              text="Import a browser extension recording JSON file to preview redacted events and compile it."
            />
          ) : (
            <div className="stack-list">
              {rawList.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  className={selectedRaw?.id === item.id ? 'list-card active' : 'list-card'}
                  onClick={() => void selectRecording(item.id)}
                >
                  <div className="list-card-top">
                    <strong>{item.name || item.recording_id}</strong>
                    <span className="badge">{item.event_count} events</span>
                  </div>
                  <div className="hint">
                    {item.size_bytes} bytes · {formatDateTime(item.created_at)}
                  </div>
                </button>
              ))}
            </div>
          )}
        </section>
      </div>

      {loadingDetail && <LoadingState label="Loading redacted recording…" />}

      {selectedRaw && !loadingDetail && (
        <section className="panel section-gap">
          <div className="panel-heading">
            <div>
              <h2>2. Redacted event preview</h2>
              <p className="hint">
                Stored ID <code>{selectedRaw.id}</code> · Source ID <code>{selectedRaw.recording_id}</code> ·{' '}
                {selectedRaw.event_count} events · {selectedRaw.size_bytes} bytes
              </p>
            </div>
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Kind</th>
                  <th>URL</th>
                  <th>Selectors</th>
                  <th>Value</th>
                  <th>Context</th>
                </tr>
              </thead>
              <tbody>
                {selectedRaw.recording.events.map((ev, index) => (
                  <tr key={`${index}-${ev.timestamp}`}>
                    <td>{index + 1}</td>
                    <td>
                      <span className="badge">{ev.kind}</span>
                    </td>
                    <td className="break-cell">{ev.url}</td>
                    <td className="break-cell">
                      {ev.selectors?.length
                        ? ev.selectors.map((sel, sIdx) => (
                            <div key={sIdx}>
                              <code>{formatSelector(sel)}</code>
                            </div>
                          ))
                        : '—'}
                    </td>
                    <td className="break-cell">
                      {ev.value !== undefined && ev.value !== null && ev.value !== '' ? (
                        <code>{ev.value}</code>
                      ) : ev.kind === 'fill' || ev.kind === 'select' || ev.kind === 'observe' ? (
                        <span className="badge write">Redacted / empty</span>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="break-cell">
                      {ev.context && Object.keys(ev.context).length > 0 ? (
                        <code>{JSON.stringify(ev.context)}</code>
                      ) : (
                        '—'
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="compile-box">
            <h3>3. Compile to draft workflow</h3>
            <div className="compile-controls">
              <label>
                Model (optional)
                <input
                  value={compileModel}
                  onChange={(e) => setCompileModel(e.target.value)}
                  placeholder="gpt-4o-mini"
                />
              </label>
              <label className="checkbox-field">
                <input
                  type="checkbox"
                  checked={useRetrieval}
                  onChange={(e) => setUseRetrieval(e.target.checked)}
                />
                <span>Use knowledge retrieval</span>
              </label>
              {useRetrieval && (
                <>
                  <label>
                    Retrieval query (optional)
                    <input
                      value={retrievalQuery}
                      onChange={(e) => setRetrievalQuery(e.target.value)}
                      placeholder="company contact update"
                    />
                  </label>
                  <label>
                    Retrieval limit (1–10)
                    <input
                      type="number"
                      min={1}
                      max={10}
                      value={retrievalLimit}
                      onChange={(e) => {
                        const val = Number.parseInt(e.target.value, 10)
                        setRetrievalLimit(Number.isNaN(val) ? 5 : val)
                      }}
                    />
                  </label>
                </>
              )}
              <button
                type="button"
                className="primary"
                disabled={compiling}
                onClick={() => void compileSelected()}
              >
                {compiling ? 'Compiling…' : 'Compile to draft'}
              </button>
            </div>

            {compiling && (
              <div className="compile-progress" role="status" aria-live="polite">
                <div className="progress-track" aria-label="Compilation progress">
                  <div className="progress-fill" />
                </div>
                <p className="muted small">
                  Compiling redacted recording with configured LLM provider…
                </p>
              </div>
            )}

            {compileError && (
              <ErrorBox
                text={compileError.message}
                category={compileError.category}
                validationErrors={compileError.validationErrors}
                action={
                  compileError.category === 'unauthorized' && onUnauthorized ? (
                    <button type="button" className="secondary small-btn" onClick={onUnauthorized}>
                      Update credentials
                    </button>
                  ) : undefined
                }
              />
            )}
          </div>
        </section>
      )}

      {compiled && draft && (
        <section className="section-gap">
          <div className="panel">
            <div className="panel-heading">
              <div>
                <h2>4. Draft compilation report</h2>
                <p className="hint">
                  Model: <strong>{compiled.model}</strong> · Compiled {formatDateTime(compiled.compiled_at)}
                </p>
              </div>
              {compiled.usage && (
                <div className="usage-chips" aria-label="Model token usage">
                  {compiled.usage.prompt_tokens !== undefined && (
                    <span className="evidence">Prompt: {compiled.usage.prompt_tokens}</span>
                  )}
                  {compiled.usage.completion_tokens !== undefined && (
                    <span className="evidence">Completion: {compiled.usage.completion_tokens}</span>
                  )}
                  {compiled.usage.total_tokens !== undefined && (
                    <span className="evidence">Total: {compiled.usage.total_tokens}</span>
                  )}
                </div>
              )}
            </div>

            {compiled.warnings.length > 0 && (
              <div className="execution-note uncertain" role="note">
                <strong>Compiler warnings</strong>
                <ul className="validation-list">
                  {compiled.warnings.map((warning, idx) => (
                    <li key={idx}>{warning}</li>
                  ))}
                </ul>
              </div>
            )}

            {compiled.decisions.length > 0 && (
              <div className="decisions-list">
                <h3>Compiler decisions</h3>
                {compiled.decisions.map((decision, idx) => (
                  <div className="decision-item" key={`${decision.action_id}-${idx}`}>
                    <strong>
                      <code>{decision.action_id || 'workflow'}</code>
                    </strong>
                    <p className="muted small">{decision.explanation}</p>
                    {decision.evidence.length > 0 && (
                      <div>
                        {decision.evidence.map((ev, eIdx) => (
                          <span className="evidence" key={eIdx}>
                            {ev}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <ActionEditor
            definition={draft}
            title="Review and edit compiled draft"
            subtitle="Inspect steps, selectors, parameters, and risk before persisting version 1."
            onChange={setDraft}
          />

          <div className="panel section-gap">
            {saveError && (
              <ErrorBox
                text={saveError.message}
                category={saveError.category}
                validationErrors={saveError.validationErrors}
              />
            )}
            {savedResult && (
              <div className="success" role="status">
                Saved workflow <code>{savedResult.id}</code> v{savedResult.version}.
                {savedResult.knowledge && (
                  <span>
                    {' '}
                    Knowledge index: <strong>{savedResult.knowledge.status}</strong>
                    {savedResult.knowledge.error ? ` (${savedResult.knowledge.error})` : ''}
                  </span>
                )}
              </div>
            )}
            <div className="form-actions">
              <button type="button" className="primary" disabled={saving} onClick={() => void saveDraft()}>
                {saving ? 'Saving workflow…' : 'Save validated workflow'}
              </button>
            </div>
          </div>
        </section>
      )}
    </>
  )
}
