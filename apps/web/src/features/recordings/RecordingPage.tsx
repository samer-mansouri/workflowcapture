import { useState, type FormEvent } from 'react'
import { apiJson, errorInfo, type ErrorInfo } from '../../lib/api'
import { describeEvent, formatSelector } from '../../lib/describe'
import { locateErrors } from '../../lib/edit'
import { formatBytes, formatDateTime, formatDuration, humanize, plural, shortId } from '../../lib/format'
import { navigate, paths } from '../../lib/router'
import { isSensitiveName, REDACTED } from '../../lib/sensitive'
import { useNotify, useResource, useSession } from '../../lib/session'
import type { CompileRequest, CompileResponse, Definition, RawRecording, RawRecordingEvent, Workflow } from '../../lib/types'
import { useWorkflows } from '../../lib/workflows'
import { Button } from '../../ui/Button'
import { Disclosure } from '../../ui/Disclosure'
import { Loading, Message, RequestError } from '../../ui/Feedback'
import { CheckboxField, TextField } from '../../ui/Field'
import { Facts, PageHeader, Section } from '../../ui/Page'
import { Sentence } from '../../ui/Prose'
import { useUnsavedChanges } from '../../ui/useUnsavedChanges'
import { DefinitionEditor } from '../workflows/DefinitionEditor'
import { savedMessage } from '../workflows/savedMessage'

export function RecordingPage({ id }: { id: string }) {
  const { credentials } = useSession()
  const recording = useResource(`recording:${id}`, (signal) =>
    apiJson<RawRecording>(`/v1/recordings/raw/${encodeURIComponent(id)}`, credentials, { signal }),
  )
  const [draft, setDraft] = useState<CompileResponse | null>(null)
  const parent = { href: paths.recordings(), label: 'Recordings' }
  const item = recording.data
  if (!item) {
    return (
      <>
        <PageHeader title="Recording" parent={parent} />
        {recording.error ? (
          <RequestError
            error={recording.error}
            title="Could not load this recording"
            onRetry={() => void recording.reload()}
          />
        ) : (
          <Loading label="Loading recording" rows={6} />
        )}
      </>
    )
  }
  const name = item.name || `Recording ${shortId(item.recording_id)}`
  if (draft) return <DraftReview compiled={draft} recordingName={name} onDiscard={() => setDraft(null)} />
  const events = item.recording.events
  const start = events[0]?.timestamp
  return (
    <>
      <PageHeader title={name} parent={parent}>
        <div className="fact-line">
          <span>{plural(item.event_count, 'event')}</span>
          <span>{formatBytes(item.size_bytes)}</span>
          <span>Imported {formatDateTime(item.created_at)}</span>
        </div>
      </PageHeader>
      <div className="split">
        <Section title="What was recorded" aside={<span className="small muted">Select an event for its details</span>}>
          <ol className="events">
            {events.map((event, index) => (
              <li key={index}>
                <span className="track-number">{index + 1}</span>
                <EventSummary event={event} />
                <span className="number muted small">{index > 0 && formatDuration((event.timestamp - start) * 1000)}</span>
              </li>
            ))}
          </ol>
        </Section>
        <aside className="side side-first">
          <CompileForm recording={item} onCompiled={setDraft} />
        </aside>
      </div>
    </>
  )
}

function EventSummary({ event }: { event: RawRecordingEvent }) {
  const redacted = event.value === REDACTED
  return (
    <details>
      <summary>
        <Sentence fragments={describeEvent(redacted ? { ...event, value: 'a hidden value' } : event)} />
      </summary>
      <dl className="step-details">
        <div>
          <dt>Page</dt>
          <dd>
            <code>{event.url}</code>
          </dd>
        </div>
        {(event.selectors || []).length > 0 && (
          <div>
            <dt>Element found by</dt>
            <dd>
              {(event.selectors || []).map((selector, index) => (
                <div key={index}>
                  <code>{formatSelector(selector)}</code>
                </div>
              ))}
            </dd>
          </div>
        )}
        {event.context && Object.keys(event.context).length > 0 && (
          <div>
            <dt>Context</dt>
            <dd>
              <code>{JSON.stringify(event.context)}</code>
            </dd>
          </div>
        )}
      </dl>
    </details>
  )
}

function CompileForm({ recording, onCompiled }: { recording: RawRecording; onCompiled: (result: CompileResponse) => void }) {
  const { credentials } = useSession()
  const [model, setModel] = useState('')
  const [useRetrieval, setUseRetrieval] = useState(true)
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState('5')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ErrorInfo | null>(null)
  const limitError = useRetrieval && !/^(?:[1-9]|10)$/.test(limit.trim()) ? 'Enter a number from 1 to 10.' : null

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (limitError) return
    setBusy(true)
    setError(null)
    const request: CompileRequest = {
      ...(model.trim() ? { model: model.trim() } : {}),
      use_retrieval: useRetrieval,
      ...(useRetrieval && query.trim() ? { retrieval_query: query.trim() } : {}),
      ...(useRetrieval ? { retrieval_limit: Number(limit) } : {}),
    }
    try {
      onCompiled(
        await apiJson<CompileResponse>(`/v1/recordings/${encodeURIComponent(recording.id)}/compile`, credentials, {
          method: 'POST',
          body: JSON.stringify(request),
        }),
      )
      window.scrollTo(0, 0)
    } catch (cause) {
      setError(errorInfo(cause))
      setBusy(false)
    }
  }

  return (
    <Section title="Compile into a workflow">
      <form className="form-stack" onSubmit={submit}>
        <p className="muted">
          A language model turns these events into named steps and inputs. You get a draft to check. Nothing is saved or run.
        </p>
        <Disclosure summary="Options">
          <div className="form-stack">
            <TextField
              label="Model"
              optional
              hint="Leave empty to use the server’s model"
              spellCheck={false}
              value={model}
              onChange={(event) => setModel(event.target.value)}
            />
            <CheckboxField
              label="Use similar saved steps"
              hint="Looks up steps from this project’s workflows, when Step search is set up"
              checked={useRetrieval}
              onChange={(event) => setUseRetrieval(event.target.checked)}
            />
            {useRetrieval && (
              <>
                <TextField
                  label="Look for"
                  optional
                  hint="Uses the recording’s name when empty"
                  maxLength={500}
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
                <TextField
                  label="How many"
                  inputMode="numeric"
                  value={limit}
                  error={limitError}
                  onChange={(event) => setLimit(event.target.value)}
                />
              </>
            )}
          </div>
        </Disclosure>
        {error && <RequestError error={error} title="The recording was not compiled" />}
        <div>
          <Button type="submit" variant="primary" busy={busy}>
            {busy ? 'Compiling…' : 'Compile'}
          </Button>
        </div>
        {busy && <p role="status">This usually takes less than a minute. Keep this page open.</p>}
      </form>
    </Section>
  )
}

/** The compiled result, editable, before it exists as a saved workflow. */
function DraftReview({
  compiled,
  recordingName,
  onDiscard,
}: {
  compiled: CompileResponse
  recordingName: string
  onDiscard: () => void
}) {
  const { credentials } = useSession()
  const notify = useNotify()
  const workflows = useWorkflows()
  const [draft, setDraft] = useState<Definition>(compiled.definition)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ErrorInfo | null>(null)
  const leaveDialog = useUnsavedChanges(true, 'This draft has not been saved. Compiling again would create a new one.')
  const existing = (workflows.data || []).filter((item) => item.id === draft.id)

  async function save() {
    setBusy(true)
    setError(null)
    try {
      const saved = await apiJson<Workflow>('/v1/recordings', credentials, {
        method: 'POST',
        body: JSON.stringify({ workflow: draft }),
      })
      notify(savedMessage(saved))
      void workflows.reload()
      navigate(paths.workflow(saved.id), { force: true })
    } catch (cause) {
      setError(locateErrors(errorInfo(cause), draft))
      setBusy(false)
    }
  }

  const hasSecret = Object.keys(draft.parameters || {}).some(isSensitiveName)
  const usage = Object.entries(compiled.usage || {}).filter(([, value]) => typeof value === 'number')
  return (
    <>
      {leaveDialog}
      <PageHeader title="Check the draft" description={`Compiled from ${recordingName}. Correct anything that is wrong, then save it.`} />
      {compiled.warnings.length > 0 && (
        <Message tone="warning" title={plural(compiled.warnings.length, 'point', 'points') + ' to check'}>
          <ul className="plain-list">
            {compiled.warnings.map((warning, index) => (
              <li key={index}>{warning}</li>
            ))}
          </ul>
        </Message>
      )}
      {!hasSecret && (
        <Message tone="info" title="Does this workflow sign in?">
          <p>
            Passwords are never recorded, so the draft has no step for one. Add an input such as{' '}
            <code>account_password</code> and a step that enters it before the sign-in button.
          </p>
        </Message>
      )}
      <div className="message-gap">
        <DefinitionEditor definition={draft} onChange={setDraft} />
      </div>
      <Section title="How it was compiled">
        <Facts
          items={[
            { label: 'Model', value: compiled.model },
            { label: 'Compiled', value: formatDateTime(compiled.compiled_at) },
            ...usage.map(([key, value]) => ({ label: humanize(key), value: Number(value).toLocaleString('en-GB') })),
          ]}
        />
        {compiled.decisions.length > 0 && (
          <Disclosure summary={plural(compiled.decisions.length, 'decision')}>
            <ul className="decisions">
              {compiled.decisions.map((decision, index) => (
                <li key={index}>
                  {decision.explanation}
                  <div className="small muted">
                    {decision.action_id && (
                      <>
                        Step <code>{decision.action_id}</code>{' '}
                      </>
                    )}
                    {decision.evidence.length > 0 && `based on ${decision.evidence.join(', ')}`}
                  </div>
                </li>
              ))}
            </ul>
          </Disclosure>
        )}
      </Section>
      <div className="save-bar">
        {error && (
          <div className="save-error">
            <RequestError error={error} title="The workflow was not saved" />
          </div>
        )}
        <Button variant="primary" busy={busy} onClick={() => void save()}>
          {busy ? 'Saving…' : 'Save workflow'}
        </Button>
        <Button variant="danger" disabled={busy} onClick={onDiscard}>
          Discard draft
        </Button>
        {existing.length > 0 && (
          <span className="muted">
            <code>{draft.id}</code> already exists, so this becomes version{' '}
            {Math.max(...existing.map((item) => item.version)) + 1}. Change the ID to keep them apart.
          </span>
        )}
      </div>
    </>
  )
}
