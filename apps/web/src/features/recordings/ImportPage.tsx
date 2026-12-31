import { useState, type DragEvent, type FormEvent } from 'react'
import { apiJson, errorInfo, type ErrorInfo } from '../../lib/api'
import { plural } from '../../lib/format'
import { parseRecording, type ImportCandidate } from '../../lib/recordings'
import { navigate, paths } from '../../lib/router'
import { useNotify, useSession } from '../../lib/session'
import type { RawRecording } from '../../lib/types'
import { Button } from '../../ui/Button'
import { Disclosure } from '../../ui/Disclosure'
import { Message, RequestError } from '../../ui/Feedback'
import { TextAreaField, TextField } from '../../ui/Field'
import { Icon } from '../../ui/Icon'
import { PageHeader } from '../../ui/Page'

export function ImportPage() {
  const { credentials } = useSession()
  const notify = useNotify()
  const [candidate, setCandidate] = useState<ImportCandidate | null>(null)
  const [source, setSource] = useState('')
  const [name, setName] = useState('')
  const [pasted, setPasted] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const [error, setError] = useState<ErrorInfo | null>(null)
  const [busy, setBusy] = useState(false)
  const [over, setOver] = useState(false)

  function accept(text: string, label: string, fallbackName: string) {
    setError(null)
    try {
      const next = parseRecording(text)
      setCandidate(next)
      setSource(label)
      setProblem(null)
      setName((current) => current || next.name || fallbackName)
    } catch (cause) {
      setCandidate(null)
      setProblem(cause instanceof Error ? cause.message : 'This file could not be read.')
    }
  }

  async function readFile(file: File | undefined) {
    if (!file) return
    accept(await file.text(), file.name, file.name.replace(/\.json$/i, ''))
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!candidate) return
    setBusy(true)
    setError(null)
    try {
      const created = await apiJson<RawRecording>('/v1/recordings/raw', credentials, {
        method: 'POST',
        body: JSON.stringify({ ...(name.trim() ? { name: name.trim() } : {}), recording: candidate.recording }),
      })
      // The original may hold secrets. From here on only the redacted copy from the server is shown.
      setCandidate(null)
      setPasted('')
      notify('Recording imported. Sensitive values were removed.')
      navigate(paths.recording(created.id))
    } catch (cause) {
      setError(errorInfo(cause))
      setBusy(false)
    }
  }

  return (
    <>
      <PageHeader
        title="Import a recording"
        parent={{ href: paths.recordings(), label: 'Recordings' }}
        description="Choose the file you exported from the browser extension."
      />
      <form className="run-form" onSubmit={submit}>
        <label
          className="drop"
          data-over={over || undefined}
          onDragOver={(event) => {
            event.preventDefault()
            setOver(true)
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(event: DragEvent) => {
            event.preventDefault()
            setOver(false)
            void readFile(event.dataTransfer.files[0])
          }}
        >
          <Icon name="upload" size={24} />
          <strong>{candidate ? source : 'Choose a recording file, or drop it here'}</strong>
          <span className="muted">
            {candidate ? `${plural(candidate.recording.events.length, 'event')} found. Choose again to replace it.` : 'JSON'}
          </span>
          <input
            type="file"
            className="visually-hidden"
            aria-label="Recording file"
            accept="application/json,.json"
            onChange={(event) => {
              void readFile(event.target.files?.[0])
              event.target.value = ''
            }}
          />
        </label>
        {problem && (
          <Message tone="error" role="alert" title="This recording cannot be imported">
            <p>{problem}</p>
          </Message>
        )}
        <Disclosure summary="Paste the recording instead">
          <div className="form-stack">
            <TextAreaField
              label="Recording JSON"
              spellCheck={false}
              value={pasted}
              onChange={(event) => setPasted(event.target.value)}
            />
            <div>
              <Button disabled={!pasted.trim()} onClick={() => accept(pasted, 'Pasted recording', '')}>
                Use this text
              </Button>
            </div>
          </div>
        </Disclosure>
        <TextField label="Name" optional maxLength={256} value={name} onChange={(event) => setName(event.target.value)} />
        <p className="muted small">
          Passwords, tokens and card numbers are removed by the server before the recording is stored.
        </p>
        {error && <RequestError error={error} title="The recording was not imported" />}
        <div className="form-actions">
          <Button type="submit" variant="primary" disabled={!candidate} busy={busy}>
            {busy ? 'Importing…' : 'Import'}
          </Button>
        </div>
      </form>
    </>
  )
}
