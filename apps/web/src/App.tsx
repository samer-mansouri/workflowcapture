import { useEffect, useMemo, useState } from 'react'
import './styles.css'

type Workflow = { id: string; version: number; created_at: string; definition: Definition }
type Definition = { id: string; name: string; objective: string; risk: 'read' | 'write'; actions: Action[]; parameters?: Record<string, Parameter>; outputs?: string[]; review_required?: boolean; [key: string]: unknown }
type Action = { id: string; kind: string; [key: string]: unknown }
type Parameter = { type: string; required: boolean; default?: unknown }
type Credentials = { projectId: string; token: string }
type Screen = 'workflows' | 'record'

const initialWorkflow = JSON.stringify({ version: '1', id: 'my-workflow', name: 'My workflow', objective: 'Describe the browser task', actions: [{ id: 'open_page', kind: 'navigate', url: 'https://example.com' }], risk: 'read', review_required: false }, null, 2)

function App() {
  const [credentials, setCredentials] = useState<Credentials | null>(() => JSON.parse(localStorage.getItem('workflowcapture.credentials') || 'null'))
  const [screen, setScreen] = useState<Screen>('workflows')
  const [selected, setSelected] = useState<Workflow | null>(null)
  const [workflows, setWorkflows] = useState<Workflow[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadWorkflows = async () => {
    if (!credentials) return
    setLoading(true); setError(null)
    try {
      const response = await api('/v1/workflows', credentials)
      const body = await response.json()
      if (!response.ok) throw new Error(message(body, response.status))
      setWorkflows(body.items || [])
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to load workflows') } finally { setLoading(false) }
  }

  useEffect(() => { void loadWorkflows() }, [credentials])
  const projectLabel = credentials?.projectId || 'No project selected'

  if (!credentials) return <ProjectSetup onConnect={(next) => { localStorage.setItem('workflowcapture.credentials', JSON.stringify(next)); setCredentials(next) }} />
  return <div className="app-shell">
    <header className="topbar"><div className="brand"><span className="brand-mark">W</span><span>WorkflowCapture</span></div><div className="project-chip"><span className="status-dot" />{projectLabel}<button className="text-button" onClick={() => { localStorage.removeItem('workflowcapture.credentials'); setCredentials(null) }}>Change</button></div></header>
    <div className="layout"><aside className="sidebar"><div className="eyebrow">Workspace</div><button className={screen === 'workflows' ? 'nav-item active' : 'nav-item'} onClick={() => { setScreen('workflows'); setSelected(null) }}><span>▦</span> Workflows</button><button className={screen === 'record' ? 'nav-item active' : 'nav-item'} onClick={() => { setScreen('record'); setSelected(null) }}><span>●</span> New recording</button><div className="sidebar-footer">API connected<br /><code>/v1</code></div></aside><main className="main">{screen === 'record' ? <Recording credentials={credentials} onSaved={() => { setScreen('workflows'); void loadWorkflows() }} /> : selected ? <WorkflowDetail workflow={selected} credentials={credentials} onBack={() => setSelected(null)} /> : <WorkflowList workflows={workflows} loading={loading} error={error} onRetry={loadWorkflows} onSelect={setSelected} onRecord={() => setScreen('record')} />}</main></div>
  </div>
}

function ProjectSetup({ onConnect }: { onConnect: (credentials: Credentials) => void }) {
  const [projectId, setProjectId] = useState(''); const [token, setToken] = useState(''); const [error, setError] = useState<string | null>(null); const [busy, setBusy] = useState(false)
  async function submit(event: React.FormEvent) { event.preventDefault(); setBusy(true); setError(null); const next = { projectId: projectId.trim(), token: token.trim() }; try { const response = await api('/ready', next); if (!response.ok) throw new Error('The API is not ready'); onConnect(next) } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not connect') } finally { setBusy(false) } }
  return <div className="setup"><div className="setup-card"><div className="brand large"><span className="brand-mark">W</span><span>WorkflowCapture</span></div><p className="muted">Select a project to manage its recorded workflows.</p><form onSubmit={submit}><label>Project ID<input required value={projectId} onChange={e => setProjectId(e.target.value)} placeholder="p1" /></label><label>Bearer token<input required type="password" value={token} onChange={e => setToken(e.target.value)} placeholder="API token" /></label>{error && <ErrorBox text={error} />}<button className="primary full" disabled={busy}>{busy ? 'Connecting…' : 'Connect to project'}</button></form><p className="hint">Your token stays in this browser and is sent only to the configured API origin.</p></div></div>
}

export function WorkflowList({ workflows, loading, error, onRetry, onSelect, onRecord }: { workflows: Workflow[]; loading: boolean; error: string | null; onRetry: () => void; onSelect: (w: Workflow) => void; onRecord: () => void }) {
  return <><div className="page-heading"><div><div className="eyebrow">Project workflows</div><h1>Workflows</h1><p className="muted">Recorded browser tasks available in this project.</p></div><button className="primary" onClick={onRecord}>＋ New recording</button></div>{error ? <EmptyState title="Couldn’t load workflows" text={error} action={<button className="secondary" onClick={onRetry}>Try again</button>} /> : loading ? <div className="loading">Loading workflows…</div> : workflows.length === 0 ? <EmptyState title="No workflows yet" text="Record a browser task to create the first workflow in this project." action={<button className="primary" onClick={onRecord}>＋ New recording</button>} /> : <div className="workflow-grid">{workflows.map(workflow => <button className="workflow-card" key={`${workflow.id}-${workflow.version}`} onClick={() => onSelect(workflow)}><div className="card-top"><span className="workflow-icon">↗</span><span className={workflow.definition.risk === 'write' ? 'badge write' : 'badge'}>{workflow.definition.risk}</span></div><h2>{workflow.definition.name || workflow.id}</h2><p>{workflow.definition.objective}</p><div className="card-meta"><span>v{workflow.version}</span><span>{workflow.definition.actions?.length || 0} actions</span><span>{formatDate(workflow.created_at)}</span></div></button>)}</div>}</>
}

function WorkflowDetail({ workflow, credentials, onBack }: { workflow: Workflow; credentials: Credentials; onBack: () => void }) {
  const [execution, setExecution] = useState<string | null>(null); const [error, setError] = useState<string | null>(null); const [busy, setBusy] = useState(false)
  async function run() { setBusy(true); setError(null); try { const response = await api(`/v1/workflows/${encodeURIComponent(workflow.id)}/versions/${workflow.version}/executions`, credentials, { method: 'POST', body: JSON.stringify({ inputs: {}, approved: workflow.definition.risk === 'write' }) }); const body = await response.json(); if (!response.ok) throw new Error(message(body, response.status)); setExecution(body.id) } catch (cause) { setError(cause instanceof Error ? cause.message : 'Execution could not be queued') } finally { setBusy(false) } }
  const parameters = Object.entries(workflow.definition.parameters || {})
  return <><button className="back" onClick={onBack}>← All workflows</button><div className="detail-heading"><div><div className="eyebrow">Workflow · v{workflow.version}</div><h1>{workflow.definition.name || workflow.id}</h1><p className="muted">{workflow.definition.objective}</p></div><button className="primary" onClick={run} disabled={busy}>{busy ? 'Queueing…' : 'Run workflow'}</button></div>{error && <ErrorBox text={error} />}{execution && <div className="success">Execution queued <code>{execution}</code></div>}<div className="detail-columns"><section className="panel"><h2>Actions <span className="count">{workflow.definition.actions.length}</span></h2><div className="action-list">{workflow.definition.actions.map((action, index) => <div className="action-row" key={action.id}><span className="step-number">{index + 1}</span><div><strong>{action.kind}</strong><div className="muted small">{action.id}</div></div></div>)}</div></section><section className="panel"><h2>Details</h2><dl className="details"><dt>Risk</dt><dd><span className={workflow.definition.risk === 'write' ? 'badge write' : 'badge'}>{workflow.definition.risk}</span></dd><dt>Created</dt><dd>{formatDate(workflow.created_at)}</dd><dt>Parameters</dt><dd>{parameters.length ? parameters.map(([name, value]) => <div className="parameter" key={name}><code>{name}</code><span>{value.type}{value.required ? ' · required' : ''}</span></div>) : <span className="muted">No inputs</span>}</dd></dl></section></div></>
}

function Recording({ credentials, onSaved }: { credentials: Credentials; onSaved: () => void }) { const [json, setJson] = useState(initialWorkflow); const [error, setError] = useState<string | null>(null); const [busy, setBusy] = useState(false); async function save(event: React.FormEvent) { event.preventDefault(); setError(null); let workflow: unknown; try { workflow = JSON.parse(json) } catch { setError('Enter valid JSON before saving'); return } setBusy(true); try { const response = await api('/v1/recordings', credentials, { method: 'POST', body: JSON.stringify({ workflow }) }); const body = await response.json(); if (!response.ok) throw new Error(message(body, response.status)); onSaved() } catch (cause) { setError(cause instanceof Error ? cause.message : 'Recording could not be saved') } finally { setBusy(false) } } return <><div className="back" onClick={onSaved}>← All workflows</div><div className="page-heading"><div><div className="eyebrow">Capture workflow</div><h1>New recording</h1><p className="muted">Submit the validated workflow produced by a browser recording.</p></div></div><form className="record-form" onSubmit={save}><label>Workflow JSON<textarea value={json} onChange={e => setJson(e.target.value)} spellCheck={false} /></label><p className="hint">The API validates workflow schema, versions, risk, and actions when you save.</p>{error && <ErrorBox text={error} />}<div className="form-actions"><button className="secondary" type="button" onClick={onSaved}>Cancel</button><button className="primary" disabled={busy}>{busy ? 'Saving…' : 'Save recording'}</button></div></form></> }

function EmptyState({ title, text, action }: { title: string; text: string; action: React.ReactNode }) { return <div className="empty"><div className="empty-icon">◌</div><h2>{title}</h2><p className="muted">{text}</p>{action}</div> }
function ErrorBox({ text }: { text: string }) { return <div className="error" role="alert">{text}</div> }
async function api(path: string, credentials: Credentials, init: RequestInit = {}) { return fetch(`${import.meta.env.VITE_API_BASE_URL || ''}${path}`, { ...init, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${credentials.token}`, 'X-Project-ID': credentials.projectId, ...(init.headers || {}) } }) }
function message(body: { detail?: { message?: string } | string; message?: string }, status: number) { return (typeof body.detail === 'string' ? body.detail : body.detail?.message || body.message) || `Request failed (${status})` }
function formatDate(value: string) { const date = new Date(value); return Number.isNaN(date.valueOf()) ? value : date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }) }

export default App
