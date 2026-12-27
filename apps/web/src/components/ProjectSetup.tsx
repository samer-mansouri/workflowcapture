import { useState } from 'react'
import { api, errorInfo, parseApiError } from '../api'
import type { Credentials } from '../types'
import { ErrorBox } from './EmptyState'

export function ProjectSetup({ onConnect }: { onConnect: (credentials: Credentials) => void }) {
  const [projectId, setProjectId] = useState('')
  const [token, setToken] = useState('')
  const [error, setError] = useState<ReturnType<typeof errorInfo> | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    const next = { projectId: projectId.trim(), token: token.trim() }
    try {
      const response = await api('/v1/workflows', next)
      let body: unknown = {}
      try {
        body = await response.json()
      } catch {
        body = {}
      }
      if (!response.ok) throw parseApiError(body, response.status)
      onConnect(next)
    } catch (cause) {
      setError(errorInfo(cause, 'Could not connect'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="setup">
      <div className="setup-card">
        <div className="brand large">
          <span className="brand-mark" aria-hidden="true">
            W
          </span>
          <span>WorkflowCapture</span>
        </div>
        <p className="muted">Connect to a project to manage its recorded workflows, executions, and capabilities.</p>
        <form onSubmit={submit}>
          <label>
            Project ID
            <input
              required
              autoComplete="username"
              value={projectId}
              onChange={(e) => setProjectId(e.target.value)}
              placeholder="p1"
            />
          </label>
          <label>
            Bearer token
            <input
              required
              type="password"
              autoComplete="current-password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="API token"
            />
          </label>
          {error && <ErrorBox text={error.message} category={error.category} />}
          <button type="submit" className="primary full" disabled={busy}>
            {busy ? 'Connecting…' : 'Connect to project'}
          </button>
        </form>
        <p className="hint">Credentials are stored in this browser tab and sent to the configured API origin.</p>
      </div>
    </main>
  )
}
