import { apiList } from '../../lib/api'
import { shortUrl } from '../../lib/describe'
import { formatBytes, formatDateTime, plural, shortId } from '../../lib/format'
import { paths } from '../../lib/router'
import { useResource, useSession } from '../../lib/session'
import type { RawRecording } from '../../lib/types'
import { LinkButton } from '../../ui/Button'
import { Empty, Loading, RequestError, StaleNotice } from '../../ui/Feedback'
import { Link } from '../../ui/Link'
import { PageHeader } from '../../ui/Page'

const LIMIT = 500

export function RecordingListPage() {
  const { credentials } = useSession()
  const recordings = useResource('recordings', (signal) =>
    apiList<RawRecording>(`/v1/recordings/raw?limit=${LIMIT}`, credentials, { signal }),
  )
  const items = recordings.data || []
  const importButton = (
    <LinkButton href={paths.importRecording()} variant="primary" icon="upload">
      Import recording
    </LinkButton>
  )
  return (
    <>
      <PageHeader
        title="Recordings"
        description="Tasks captured with the browser extension. Each can be compiled into a workflow."
        actions={items.length > 0 && importButton}
      />
      {recordings.data && recordings.error && (
        <StaleNotice message={recordings.error.message} onRetry={() => void recordings.reload()} />
      )}
      {recordings.loading ? (
        <Loading label="Loading recordings" />
      ) : !recordings.data && recordings.error ? (
        <RequestError
          error={recordings.error}
          title="Could not load the recordings"
          onRetry={() => void recordings.reload()}
        />
      ) : items.length === 0 ? (
        <Empty title="No recordings yet" action={importButton}>
          In the browser extension, record a task, stop, and export it. Then import the file here.
        </Empty>
      ) : (
        <div className="table-frame">
          <table className="table table-stack">
            <thead>
              <tr>
                <th scope="col">Recording</th>
                <th scope="col">Site</th>
                <th scope="col">Events</th>
                <th scope="col">Imported</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const address = item.recording.events.find((event) => event.url)?.url
                return (
                  <tr key={item.id}>
                    <td>
                      <Link className="row-title" href={paths.recording(item.id)}>
                        {item.name || `Recording ${shortId(item.recording_id)}`}
                      </Link>
                    </td>
                    <td data-label="Site">{address ? shortUrl(address).split('/')[0] : ''}</td>
                    <td data-label="Events" className="number">
                      {plural(item.event_count, 'event')}, {formatBytes(item.size_bytes)}
                    </td>
                    <td data-label="Imported" className="number">
                      {formatDateTime(item.created_at)}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
