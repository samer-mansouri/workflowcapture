import { useState } from 'react'
import { api, apiMessage } from '../api'
import type { Credentials } from '../types'
import { ErrorBox } from './EmptyState'

export function Recording({ credentials, onSaved }: { credentials: Credentials; onSaved: () => void }) {
  const [json, setJson] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function save(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    let workflow: unknown
    try {
      workflow = JSON.parse(json)
    } catch {
      setError('Enter valid JSON before saving')
      return
    }
    setBusy(true)
    try {
      const response = await api('/v1/recordings', credentials, {
        method: 'POST',
        body: JSON.stringify({ workflow }),
      })
      const body = await response.json()
      if (!response.ok) throw new Error(apiMessage(body, response.status))
      onSaved()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Recording could not be saved')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Capture workflow</div>
          <h1>New recording</h1>
          <p className="muted">
            Paste a browser recording compiled into Workflow schema v1. The API validates it before persistence.
          </p>
        </div>
      </div>
      <form className="record-form" onSubmit={save}>
        <label>
          Workflow JSON
          <textarea
            required
            value={json}
            onChange={(e) => setJson(e.target.value)}
            spellCheck={false}
            placeholder="Paste the validated workflow definition"
          />
        </label>
        <p className="hint">No workflow is created until the backend accepts the submitted definition.</p>
        {error && <ErrorBox text={error} />}
        <div className="form-actions">
          <button className="primary" disabled={busy}>
            {busy ? 'Saving…' : 'Validate and save'}
          </button>
        </div>
      </form>
    </>
  )
}
