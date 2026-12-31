import { useSession, useResource } from '../../lib/session'
import { useWorkflows } from '../../lib/workflows'
import { Button } from '../../ui/Button'
import { Facts, PageHeader, Section } from '../../ui/Page'

type Readiness = 'ready' | 'not_ready' | 'unreachable'

async function checkServer(signal: AbortSignal): Promise<Readiness> {
  try {
    const response = await fetch(`${import.meta.env.VITE_API_BASE_URL || ''}/ready`, { signal })
    return response.ok ? 'ready' : 'not_ready'
  } catch (cause) {
    if (signal.aborted) throw cause
    return 'unreachable'
  }
}

const SERVER_TEXT: Record<Readiness, string> = {
  ready: 'Ready. The API and its database are responding.',
  not_ready: 'Running, but not ready. Check the API and database services.',
  unreachable: 'Not reachable from this browser.',
}

export function SettingsPage() {
  const { credentials, disconnect } = useSession()
  const workflows = useWorkflows()
  const server = useResource('server', checkServer)
  return (
    <>
      <PageHeader title="Connection settings" />
      <div className="settings">
        <Section title="Project">
          <Facts
            items={[
              { label: 'Project ID', value: <code>{credentials.projectId}</code> },
              {
                label: 'Project key',
                value: workflows.error?.category === 'unauthorized' ? 'Not accepted by the server' : 'Set, and never shown again',
              },
            ]}
          />
          <p className="muted settings-note">
            The key gives full access to this project, including starting runs. It is kept in this browser tab only and is
            removed when you disconnect or close the tab. There are no user accounts: everyone with the key acts as the
            same key in the audit log.
          </p>
          <Button variant="danger" onClick={disconnect}>
            Disconnect
          </Button>
        </Section>
        <Section title="Server">
          <p role="status">{server.data ? SERVER_TEXT[server.data] : 'Checking…'}</p>
          <div className="form-actions">
            <Button size="small" busy={server.loading || server.refreshing} onClick={() => void server.reload()}>
              Check again
            </Button>
          </div>
        </Section>
        <Section title="Managed on the server">
          <p className="muted settings-note">
            Project keys, the sites a workflow may open, the compiler model and step search are set by whoever runs the
            server. They cannot be read or changed here.
          </p>
        </Section>
      </div>
    </>
  )
}
