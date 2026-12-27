import { useState } from 'react'
import { api, apiMessage } from '../api'
import type { Credentials } from '../types'
import { ErrorBox } from './EmptyState'

export function ProjectSetup({ onConnect }: { onConnect: (credentials: Credentials) => void }) {
  const [projectId, setProjectId] = useState('')
  const [token, setToken] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    const next = { projectId: projectId.trim(), token: token.trim() }
    try {
      const response = await api('/v1/workflows', next)
      const body = await response.json()
      if (!response.ok) throw new Error(apiMessage(body, response.status))
      onConnect(next)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not connect')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="setup">
      <div className="setup-card">
        <div className="brand large">
          <span className="brand-mark">W</span>
          <span>WorkflowCapture</span>
        </div>
        <p className="muted">Connect to a project to manage its recorded workflows.</p>
        <form onSubmit={submit}>
          <label>
            Project ID
            <input required value={projectId} onChange={(e) => setProjectId(e.target.value)} placeholder="p1" />
          </label>
          <label>
            Bearer token
            <input
              required
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="API token"
            />
          </label>
          {error && <ErrorBox text={error} />}
          <button className="primary full" disabled={busy}>
            {busy ? 'Connecting…' : 'Connect to project'}
          </button>
        </form>
        <p className="hint">Credentials are stored in this browser tab and sent to the configured API origin.</p>
      </div>
    </div>
  )
}
