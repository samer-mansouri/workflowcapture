import { useEffect, useState } from 'react'
import { api, apiMessage, clearCredentials, loadCredentials, saveCredentials } from './api'
import type { Credentials, Execution, Screen, Workflow } from './types'
import { ExecutionMonitor } from './components/ExecutionMonitor'
import { ProjectSetup } from './components/ProjectSetup'
import { Recording } from './components/Recording'
import { WorkflowDetail } from './components/WorkflowDetail'
import { WorkflowList } from './components/WorkflowList'
import './styles.css'

export { WorkflowList } from './components/WorkflowList'
export { WorkflowDetail } from './components/WorkflowDetail'
export { ExecutionMonitor } from './components/ExecutionMonitor'

function App() {
  const [credentials, setCredentials] = useState<Credentials | null>(() => loadCredentials())
  const [screen, setScreen] = useState<Screen>('workflows')
  const [selected, setSelected] = useState<Workflow | null>(null)
  const [execution, setExecution] = useState<Execution | null>(null)
  const [workflows, setWorkflows] = useState<Workflow[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function loadWorkflows() {
    if (!credentials) return
    setLoading(true)
    setError(null)
    try {
      const response = await api('/v1/workflows', credentials)
      const body = await response.json()
      if (!response.ok) throw new Error(apiMessage(body, response.status))
      setWorkflows(body.items || [])
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Unable to load workflows')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadWorkflows()
  }, [credentials])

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

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">W</span>
          <span>WorkflowCapture</span>
        </div>
        <div className="project-chip">
          <span className="status-dot" />
          {credentials.projectId}
          <button
            className="text-button"
            onClick={() => {
              clearCredentials()
              setCredentials(null)
              setSelected(null)
              setExecution(null)
              setScreen('workflows')
            }}
          >
            Change
          </button>
        </div>
      </header>
      <div className="layout">
        <aside className="sidebar">
          <div className="eyebrow">Workspace</div>
          <button
            className={screen === 'workflows' ? 'nav-item active' : 'nav-item'}
            onClick={() => {
              setScreen('workflows')
              setSelected(null)
            }}
          >
            <span>▦</span> Workflows
          </button>
          <button
            className={screen === 'record' ? 'nav-item active' : 'nav-item'}
            onClick={() => {
              setScreen('record')
              setSelected(null)
            }}
          >
            <span>●</span> New recording
          </button>
          {execution && (
            <button
              className={screen === 'execution' ? 'nav-item active' : 'nav-item'}
              onClick={() => setScreen('execution')}
            >
              <span>◷</span> Execution monitor
            </button>
          )}
          <div className="sidebar-footer">
            Connected to API
            <br />
            <code>/v1</code>
          </div>
        </aside>
        <main className="main">
          {screen === 'record' ? (
            <Recording
              credentials={credentials}
              onSaved={() => {
                setScreen('workflows')
                void loadWorkflows()
              }}
            />
          ) : screen === 'execution' && execution ? (
            <ExecutionMonitor
              credentials={credentials}
              initial={execution}
              onBack={() => setScreen('workflows')}
            />
          ) : selected ? (
            <WorkflowDetail
              workflow={selected}
              credentials={credentials}
              onBack={() => setSelected(null)}
              onSaved={() => {
                setSelected(null)
                void loadWorkflows()
              }}
              onExecution={onExecution}
            />
          ) : (
            <WorkflowList
              workflows={workflows}
              loading={loading}
              error={error}
              onRetry={loadWorkflows}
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
