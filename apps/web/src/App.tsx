import { useCallback, useEffect, useState } from 'react'
import { api, clearCredentials, errorInfo, loadCredentials, parseApiError, saveCredentials, type ErrorCategory } from './api'
import type { Credentials, Execution, Screen, Workflow } from './types'
import { AuditLog } from './components/AuditLog'
import { CapabilitySearch } from './components/CapabilitySearch'
import { ExecutionList } from './components/ExecutionList'
import { ExecutionMonitor } from './components/ExecutionMonitor'
import { ProjectSetup } from './components/ProjectSetup'
import { Recording } from './components/Recording'
import { WorkflowDetail } from './components/WorkflowDetail'
import { WorkflowList } from './components/WorkflowList'
import './styles.css'

export { WorkflowList } from './components/WorkflowList'
export { WorkflowDetail } from './components/WorkflowDetail'
export { ExecutionMonitor } from './components/ExecutionMonitor'
export { ExecutionList } from './components/ExecutionList'
export { CapabilitySearch } from './components/CapabilitySearch'
export { Recording } from './components/Recording'
export { AuditLog } from './components/AuditLog'

const NAV_ITEMS: Array<{ id: Exclude<Screen, 'execution'>; label: string; icon: string }> = [
  { id: 'workflows', label: 'Workflows', icon: '▦' },
  { id: 'record', label: 'Recordings', icon: '●' },
  { id: 'executions', label: 'Executions', icon: '◷' },
  { id: 'capabilities', label: 'Capabilities', icon: '⌕' },
  { id: 'audit', label: 'Audit log', icon: '≡' },
]

function App() {
  const [credentials, setCredentials] = useState<Credentials | null>(() => loadCredentials())
  const [screen, setScreen] = useState<Screen>('workflows')
  const [selected, setSelected] = useState<Workflow | null>(null)
  const [execution, setExecution] = useState<Execution | null>(null)
  const [workflows, setWorkflows] = useState<Workflow[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [errorCategory, setErrorCategory] = useState<ErrorCategory>('failure')

  const disconnect = useCallback(() => {
    clearCredentials()
    setCredentials(null)
    setSelected(null)
    setExecution(null)
    setScreen('workflows')
  }, [])

  const loadWorkflows = useCallback(async () => {
    if (!credentials) return
    setLoading(true)
    setError(null)
    setErrorCategory('failure')
    try {
      const response = await api('/v1/workflows', credentials)
      let body: unknown = {}
      try {
        body = await response.json()
      } catch {
        body = {}
      }
      if (!response.ok) throw parseApiError(body, response.status)
      setWorkflows(((body as { items?: Workflow[] }).items) || [])
    } catch (cause) {
      const info = errorInfo(cause, 'Unable to load workflows')
      setError(info.message)
      setErrorCategory(info.category)
    } finally {
      setLoading(false)
    }
  }, [credentials])

  useEffect(() => {
    void loadWorkflows()
  }, [loadWorkflows])

  if (!credentials) {
    return (
      <ProjectSetup
        onConnect={(next) => {
          saveCredentials(next)
          setCredentials(next)
        }}
      />
    )
  }

  const openWorkflow = (workflow: Workflow) => {
    setSelected(workflow)
    setScreen('workflows')
  }

  const onExecution = (item: Execution) => {
    setExecution(item)
    setScreen('execution')
  }

  const navigate = (next: Exclude<Screen, 'execution'>) => {
    setScreen(next)
    if (next !== 'workflows') setSelected(null)
    if (next === 'workflows') setSelected(null)
  }

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to content
      </a>
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            W
          </span>
          <span>WorkflowCapture</span>
        </div>
        <div className="project-chip">
          <span className="status-dot" aria-hidden="true" />
          <span>{credentials.projectId}</span>
          <button type="button" className="text-button" onClick={disconnect}>
            Change
          </button>
        </div>
      </header>

      <nav className="mobile-nav" aria-label="Mobile navigation">
        {NAV_ITEMS.map((item) => {
          const active = screen === item.id || (item.id === 'executions' && screen === 'execution')
          return (
            <button
              type="button"
              key={item.id}
              aria-current={active ? 'page' : undefined}
              className={active ? 'mobile-nav-item active' : 'mobile-nav-item'}
              onClick={() => navigate(item.id)}
            >
              {item.label}
            </button>
          )
        })}
      </nav>

      <div className="layout">
        <aside className="sidebar">
          <nav aria-label="Workspace navigation">
            <div className="eyebrow">Workspace</div>
            {NAV_ITEMS.map((item) => {
              const active = screen === item.id || (item.id === 'executions' && screen === 'execution')
              return (
                <button
                  type="button"
                  key={item.id}
                  aria-current={active ? 'page' : undefined}
                  className={active ? 'nav-item active' : 'nav-item'}
                  onClick={() => navigate(item.id)}
                >
                  <span aria-hidden="true">{item.icon}</span> {item.label}
                </button>
              )
            })}
            {execution && (
              <button
                type="button"
                aria-current={screen === 'execution' ? 'page' : undefined}
                className={screen === 'execution' ? 'nav-item sub-nav active' : 'nav-item sub-nav'}
                onClick={() => setScreen('execution')}
              >
                <span aria-hidden="true">↳</span> {execution.workflow_id}
              </button>
            )}
          </nav>
          <div className="sidebar-footer">
            Connected to API
            <br />
            <code>/v1</code>
          </div>
        </aside>

        <main id="main-content" className="main">
          {screen === 'record' ? (
            <Recording
              credentials={credentials}
              onUnauthorized={disconnect}
              onSaved={(saved) => {
                void loadWorkflows()
                setSelected(saved)
                setScreen('workflows')
              }}
            />
          ) : screen === 'executions' ? (
            <ExecutionList
              credentials={credentials}
              onUnauthorized={disconnect}
              onSelect={onExecution}
            />
          ) : screen === 'execution' && execution ? (
            <ExecutionMonitor
              credentials={credentials}
              initial={execution}
              onBack={() => setScreen('executions')}
            />
          ) : screen === 'capabilities' ? (
            <CapabilitySearch credentials={credentials} onUnauthorized={disconnect} />
          ) : screen === 'audit' ? (
            <AuditLog credentials={credentials} onUnauthorized={disconnect} />
          ) : selected ? (
            <WorkflowDetail
              workflow={selected}
              credentials={credentials}
              onUnauthorized={disconnect}
              onBack={() => setSelected(null)}
              onSaved={() => {
                void loadWorkflows()
              }}
              onExecution={onExecution}
            />
          ) : (
            <WorkflowList
              workflows={workflows}
              loading={loading}
              error={error}
              errorCategory={errorCategory}
              onRetry={() => void loadWorkflows()}
              onUnauthorized={disconnect}
              onSelect={openWorkflow}
              onRecord={() => setScreen('record')}
            />
          )}
        </main>
      </div>
    </div>
  )
}

export default App
