import { useEffect, useState, type ReactNode } from 'react'
import { apiList } from '../../lib/api'
import { formatDate, formatTime, humanize } from '../../lib/format'
import { paths } from '../../lib/router'
import { useResource, useSession } from '../../lib/session'
import type { AuditEvent } from '../../lib/types'
import { useWorkflows } from '../../lib/workflows'
import { Button } from '../../ui/Button'
import { Empty, Loading, RequestError, StaleNotice } from '../../ui/Feedback'
import { Link } from '../../ui/Link'
import { PageHeader, Section } from '../../ui/Page'

const PAGE_SIZE = 100
const MAX_EVENTS = 500

export function AuditPage() {
  const { credentials } = useSession()
  const [limit, setLimit] = useState(PAGE_SIZE)
  const events = useResource('audit', (signal) =>
    apiList<AuditEvent>(`/v1/audit-events?limit=${limit}`, credentials, { signal }),
  )
  const { reload } = events
  useEffect(() => {
    if (limit > PAGE_SIZE) void reload()
  }, [limit, reload])

  const items = events.data || []
  const days: Array<{ day: string; items: AuditEvent[] }> = []
  for (const event of items) {
    const day = formatDate(event.created_at)
    const last = days[days.length - 1]
    if (last?.day === day) last.items.push(event)
    else days.push({ day, items: [event] })
  }
  return (
    <>
      <PageHeader title="Audit log" description="What was imported, compiled, saved and run in this project, newest first." />
      {events.data && events.error && (
        <StaleNotice message={events.error.message} onRetry={() => void events.reload()} />
      )}
      {events.loading ? (
        <Loading label="Loading the audit log" rows={6} />
      ) : !events.data && events.error ? (
        <RequestError error={events.error} title="Could not load the audit log" onRetry={() => void events.reload()} />
      ) : items.length === 0 ? (
        <Empty title="Nothing recorded yet">Imports, compilations, saved versions and runs will be listed here.</Empty>
      ) : (
        days.map((group) => (
          <Section key={group.day} title={group.day}>
            <ul className="audit">
              {group.items.map((event) => (
                <AuditRow key={event.id} event={event} />
              ))}
            </ul>
          </Section>
        ))
      )}
      {items.length >= limit && limit < MAX_EVENTS && (
        <div className="form-actions">
          <Button
            busy={events.refreshing}
            onClick={() => setLimit(Math.min(MAX_EVENTS, limit + PAGE_SIZE))}
          >
            Show older events
          </Button>
        </div>
      )}
    </>
  )
}

function AuditRow({ event }: { event: AuditEvent }) {
  const [open, setOpen] = useState(false)
  const detail = event.detail && Object.keys(event.detail).length > 0 ? event.detail : null
  return (
    <li>
      <time className="number muted" dateTime={event.created_at}>
        {formatTime(event.created_at)}
      </time>
      <div>
        <AuditSentence event={event} />
        {open && (
          <dl className="event-detail">
            <div>
              <dt>Event</dt>
              <dd>
                <code>{event.action}</code>
              </dd>
            </div>
            <div>
              <dt>Made with</dt>
              <dd>
                <code>{event.actor}</code>
              </dd>
            </div>
            {event.resource_id && (
              <div>
                <dt>{humanize(event.resource_type)}</dt>
                <dd>
                  <code>{event.resource_id}</code>
                </dd>
              </div>
            )}
            {detail &&
              Object.entries(detail).map(([key, value]) => (
                <div key={key}>
                  <dt>{humanize(key)}</dt>
                  <dd>
                    <code>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</code>
                  </dd>
                </div>
              ))}
          </dl>
        )}
      </div>
      <Button size="small" variant="quiet" aria-expanded={open} onClick={() => setOpen(!open)}>
        Details
      </Button>
    </li>
  )
}

function AuditSentence({ event }: { event: AuditEvent }): ReactNode {
  const workflows = useWorkflows()
  const id = event.resource_id || ''
  const version = typeof event.detail?.version === 'number' ? event.detail.version : null
  const nameOf = (workflowId: string) => {
    const match = (workflows.data || []).filter((item) => item.id === workflowId).sort((a, b) => b.version - a.version)[0]
    return match ? match.definition.name : workflowId
  }
  const workflow = (
    <Link href={paths.workflow(id, 'steps', { version })}>
      {nameOf(id)}
      {version ? `, version ${version}` : ''}
    </Link>
  )
  const recording = id ? <Link href={paths.recording(id)}>a recording</Link> : 'a recording'
  switch (event.action) {
    case 'raw_recording.created':
      return <>Imported {recording}</>
    case 'recording.compiled':
      return <>Compiled {recording} into a draft</>
    case 'recording.created':
      return <>Saved {workflow}</>
    case 'knowledge.indexed':
      return <>Added the steps of {workflow} to Step search</>
    case 'knowledge.ingestion_failed':
      return <>Could not add the steps of {workflow} to Step search</>
    case 'execution.queued': {
      const workflowId = typeof event.detail?.workflow_id === 'string' ? event.detail.workflow_id : null
      return (
        <>
          {event.detail?.approved ? 'Approved and queued ' : 'Queued '}
          <Link href={paths.run(id)}>a run</Link>
          {workflowId && ` of ${nameOf(workflowId)}`}
        </>
      )
    }
    default:
      return (
        <>
          {humanize(event.action.replace(/\./g, ' '))} {id && <code>{id}</code>}
        </>
      )
  }
}
