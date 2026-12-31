import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { AuditPage } from './features/audit/AuditPage'
import { ConnectPage } from './features/connection/ConnectPage'
import { ImportPage } from './features/recordings/ImportPage'
import { RecordingListPage } from './features/recordings/RecordingListPage'
import { RecordingPage } from './features/recordings/RecordingPage'
import { CompareRunsPage } from './features/runs/CompareRunsPage'
import { RunPage } from './features/runs/RunPage'
import { RunsPage } from './features/runs/RunsPage'
import { SearchPage } from './features/search/SearchPage'
import { SettingsPage } from './features/settings/SettingsPage'
import { WorkflowListPage } from './features/workflows/WorkflowListPage'
import { WorkflowPage } from './features/workflows/WorkflowPage'
import { clearCredentials, loadCredentials, saveCredentials } from './lib/api'
import { matchPath, navigate, paths, useLocation, type WorkflowTab } from './lib/router'
import { NoticeProvider, SessionProvider } from './lib/session'
import type { Credentials } from './lib/types'
import { WorkflowsProvider } from './lib/workflows'
import { LinkButton } from './ui/Button'
import { Icon, type IconName } from './ui/Icon'
import { Link } from './ui/Link'
import { Logo } from './ui/Logo'
import { PageHeader } from './ui/Page'

const NAVIGATION: Array<Array<{ href: string; label: string; icon: IconName }>> = [
  [
    { href: paths.workflows(), label: 'Workflows', icon: 'workflow' },
    { href: paths.runs(), label: 'Runs', icon: 'runs' },
    { href: paths.recordings(), label: 'Recordings', icon: 'recording' },
  ],
  [
    { href: paths.search(), label: 'Step search', icon: 'search' },
    { href: paths.audit(), label: 'Audit log', icon: 'audit' },
  ],
]

const WORKFLOW_TABS: WorkflowTab[] = ['run', 'runs', 'versions', 'edit']

function route(path: string, query: URLSearchParams): ReactNode {
  if (path === paths.workflows()) return <WorkflowListPage />
  const workflow = matchPath('/workflows/:id', path) || matchPath('/workflows/:id/:tab', path)
  if (workflow && (!workflow.tab || WORKFLOW_TABS.includes(workflow.tab as WorkflowTab))) {
    return <WorkflowPage key={workflow.id} id={workflow.id} tab={(workflow.tab as WorkflowTab) || 'steps'} query={query} />
  }
  if (path === paths.runs()) return <RunsPage query={query} />
  if (path === '/runs/compare') {
    const first = query.get('first') || ''
    const second = query.get('second') || ''
    return <CompareRunsPage key={`${first}:${second}`} first={first} second={second} />
  }
  const run = matchPath('/runs/:id', path)
  if (run) return <RunPage key={run.id} id={run.id} />
  if (path === paths.recordings()) return <RecordingListPage />
  if (path === paths.importRecording()) return <ImportPage />
  const recording = matchPath('/recordings/:id', path)
  if (recording) return <RecordingPage key={recording.id} id={recording.id} />
  if (path === paths.search()) return <SearchPage />
  if (path === paths.audit()) return <AuditPage />
  if (path === paths.settings()) return <SettingsPage />
  return (
    <>
      <PageHeader title="Page not found" description="This address does not lead to a page in WorkflowCapture." />
      <LinkButton href={paths.workflows()}>Go to workflows</LinkButton>
    </>
  )
}

function Shell({ credentials }: { credentials: Credentials }) {
  const { path, query } = useLocation()
  const [menuOpen, setMenuOpen] = useState(false)

  useEffect(() => {
    if (path === '/') navigate(paths.workflows(), { replace: true })
  }, [path])
  useEffect(() => {
    setMenuOpen(false)
    window.scrollTo(0, 0)
  }, [path])

  const isCurrent = (href: string) => path === href || path.startsWith(`${href}/`)
  return (
    <div className="shell">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <div
        className="shell-nav"
        data-open={menuOpen || undefined}
        onKeyDown={(event) => event.key === 'Escape' && setMenuOpen(false)}
      >
        <Link className="brand" href={paths.workflows()}>
          <Logo />
          WorkflowCapture
        </Link>
        <button
          type="button"
          className="menu-button"
          aria-expanded={menuOpen}
          aria-controls="navigation"
          onClick={() => setMenuOpen(!menuOpen)}
        >
          <Icon name={menuOpen ? 'close' : 'menu'} />
          Menu
        </button>
        <nav className="nav-links" id="navigation" aria-label="Main">
          {NAVIGATION.map((group, index) => (
            <NavigationGroup key={index} separated={index > 0}>
              {group.map((item) => (
                <Link key={item.href} href={item.href} aria-current={isCurrent(item.href) ? 'page' : undefined}>
                  <Icon name={item.icon} />
                  {item.label}
                </Link>
              ))}
            </NavigationGroup>
          ))}
        </nav>
        <Link
          className="nav-project"
          href={paths.settings()}
          aria-current={path === paths.settings() ? 'page' : undefined}
          aria-label={`Project ${credentials.projectId}, connection settings`}
        >
          <Icon name="settings" />
          <span>
            <strong>{credentials.projectId}</strong>
            <span>Connection settings</span>
          </span>
        </Link>
      </div>
      <main className="main" id="main" tabIndex={-1}>
        {route(path === '/' ? paths.workflows() : path, query)}
      </main>
    </div>
  )
}

function NavigationGroup({ separated, children }: { separated: boolean; children: ReactNode }) {
  return (
    <>
      {separated && <span className="nav-gap" aria-hidden="true" />}
      {children}
    </>
  )
}

export default function App() {
  const [credentials, setCredentials] = useState<Credentials | null>(() => loadCredentials())
  const disconnect = useCallback(() => {
    clearCredentials()
    setCredentials(null)
  }, [])

  if (!credentials) {
    return (
      <ConnectPage
        onConnect={(next) => {
          saveCredentials(next)
          setCredentials(next)
        }}
      />
    )
  }
  return (
    <SessionProvider credentials={credentials} onDisconnect={disconnect}>
      <WorkflowsProvider>
        <NoticeProvider>
          <Shell credentials={credentials} />
        </NoticeProvider>
      </WorkflowsProvider>
    </SessionProvider>
  )
}
