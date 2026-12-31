import { useEffect, useState, type CSSProperties, type FormEvent } from 'react'
import { apiList, errorInfo, type ErrorInfo } from '../../lib/api'
import type { Credentials } from '../../lib/types'
import { Button } from '../../ui/Button'
import { ErrorMessage } from '../../ui/Feedback'
import { TextField } from '../../ui/Field'
import { Icon, type IconName } from '../../ui/Icon'
import { Logo } from '../../ui/Logo'

const STORY: Array<{ icon: IconName; title: string; text: string }> = [
  { icon: 'recording', title: 'Record a task once', text: 'in the browser, with the extension' },
  { icon: 'workflow', title: 'Turn it into a workflow', text: 'with named steps and inputs you can review' },
  { icon: 'runs', title: 'Run it with new values', text: 'after you approve what will be saved' },
]

export function ConnectPage({ onConnect }: { onConnect: (credentials: Credentials) => void }) {
  const [projectId, setProjectId] = useState('')
  const [token, setToken] = useState('')
  const [error, setError] = useState<ErrorInfo | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    document.title = 'Connect | WorkflowCapture'
  }, [])

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    const next = { projectId: projectId.trim(), token: token.trim() }
    try {
      await apiList('/v1/workflows', next)
      onConnect(next)
    } catch (cause) {
      setError(errorInfo(cause))
      setBusy(false)
    }
  }

  return (
    <div className="connect">
      <div className="connect-about">
        <div className="brand">
          <Logo />
          WorkflowCapture
        </div>
        <div className="connect-story">
          <p>Show it once. Run it again with new data, and know whether it was really saved.</p>
          <ol className="track">
            {STORY.map((item, index) => (
              <li className="track-step" key={item.title} style={{ '--i': index } as CSSProperties}>
                <span className="track-node">
                  <Icon name={item.icon} size={14} />
                </span>
                <div className="track-body">
                  {item.title}
                  <span>{item.text}</span>
                </div>
              </li>
            ))}
            <li className="track-step track-check" style={{ '--i': STORY.length } as CSSProperties}>
              <span className="track-node">
                <Icon name="check" size={14} />
              </span>
              <div className="track-body">
                Get a confirmed result
                <span>or a clear warning that it could not be confirmed</span>
              </div>
            </li>
          </ol>
        </div>
      </div>
      <main className="connect-form">
        <form onSubmit={submit}>
          <h1>Connect to a project</h1>
          <p className="muted">Use the project ID and key that were printed when the project was created.</p>
          <div className="form-stack">
            <TextField
              label="Project ID"
              required
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              value={projectId}
              onChange={(event) => setProjectId(event.target.value)}
            />
            <TextField
              label="Project key"
              hint="Kept in this browser tab only, until you disconnect or close it."
              secret
              required
              autoComplete="current-password"
              value={token}
              onChange={(event) => setToken(event.target.value)}
            />
            {error && <ErrorMessage error={error} title="Could not connect" />}
            <Button type="submit" variant="primary" busy={busy}>
              {busy ? 'Connecting…' : 'Connect'}
            </Button>
          </div>
        </form>
      </main>
    </div>
  )
}
