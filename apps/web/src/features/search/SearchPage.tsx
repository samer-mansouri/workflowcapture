import { useState, type FormEvent } from 'react'
import { apiJson, errorInfo, type ErrorInfo } from '../../lib/api'
import { formatSelector } from '../../lib/describe'
import { humanize, plural } from '../../lib/format'
import { useSession } from '../../lib/session'
import type { CapabilityItem, CapabilitySearchResponse, VectorBaselineItem } from '../../lib/types'
import { Button } from '../../ui/Button'
import { Disclosure } from '../../ui/Disclosure'
import { Empty, Loading, RequestError } from '../../ui/Feedback'
import { SelectField, TextField } from '../../ui/Field'
import { PageHeader, Section } from '../../ui/Page'

export function SearchPage() {
  const { credentials } = useSession()
  const [query, setQuery] = useState('')
  const [origin, setOrigin] = useState('')
  const [limit, setLimit] = useState('5')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ErrorInfo | null>(null)
  const [result, setResult] = useState<CapabilitySearchResponse | null>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!query.trim()) return
    setBusy(true)
    setError(null)
    const params = new URLSearchParams({ q: query.trim(), limit })
    if (origin.trim()) params.set('origin', origin.trim())
    try {
      setResult(await apiJson<CapabilitySearchResponse>(`/v1/capabilities/search?${params}`, credentials))
    } catch (cause) {
      setResult(null)
      setError(errorInfo(cause))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <PageHeader
        title="Step search"
        description="Find steps in your saved workflows by describing what they do. The compiler uses the same search when it looks for similar steps."
      />
      <form className="toolbar" role="search" onSubmit={submit}>
        <TextField
          className="grow"
          label="What does the step do?"
          type="search"
          required
          maxLength={4000}
          placeholder="save a new customer"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <TextField
          label="Site"
          optional
          placeholder="https://crm.example.com"
          maxLength={512}
          value={origin}
          onChange={(event) => setOrigin(event.target.value)}
        />
        <SelectField className="narrow" label="Results" value={limit} onChange={(event) => setLimit(event.target.value)}>
          {['3', '5', '10'].map((value) => (
            <option key={value}>{value}</option>
          ))}
        </SelectField>
        <Button type="submit" variant="primary" icon="search" busy={busy}>
          Search
        </Button>
      </form>
      {error && <RequestError error={error} title="The search did not work" />}
      {busy && !result ? (
        <Loading label="Searching" />
      ) : result ? (
        <Results result={result} />
      ) : null}
    </>
  )
}

function Results({ result }: { result: CapabilitySearchResponse }) {
  if (result.items.length === 0 && result.vector_baseline.length === 0) {
    return <Empty title="No steps found">Nothing saved in this project matches “{result.query}”.</Empty>
  }
  return (
    <>
      <Section title={`${plural(result.items.length, 'step')} for “${result.query}”`}>
        <p className="muted">
          Matches in wording come first, followed by steps they depend on in the same workflow.
        </p>
        {result.items.length === 0 ? (
          <p className="muted">No connected steps were found.</p>
        ) : (
          <ol className="results">
            {result.items.map((item) => (
              <ResultRow key={item.key} item={item} />
            ))}
          </ol>
        )}
      </Section>
      {result.vector_baseline.length > 0 && (
        <Section title="Matches by wording alone">
          <p className="muted">The same search without following dependencies, for comparison.</p>
          <ol className="results">
            {result.vector_baseline.map((item) => (
              <BaselineRow key={item.id} item={item} />
            ))}
          </ol>
        </Section>
      )}
    </>
  )
}

function ResultRow({ item }: { item: CapabilityItem }) {
  const { provenance } = item
  const rows: Array<[string, string[]]> = [
    ['Found through', provenance.seed_keys],
    ['Depends on', provenance.prerequisites],
    ['Refers to', provenance.references],
    ['Finds the element by', provenance.selectors.map(formatSelector)],
  ]
  return (
    <li>
      <div className="result-head">
        <strong>{item.description || humanize(item.action)}</strong>
        <span className="number muted small">Score {item.score.toFixed(2)}</span>
      </div>
      <div className="row-note">
        {humanize(item.action)}
        {item.origin && ` on ${item.origin}`}
        {item.depth > 0 ? `, ${plural(item.depth, 'step')} away from a match` : ', matches the wording'}
      </div>
      <Disclosure summary="Why this was found">
        <dl className="event-detail">
          <div>
            <dt>Key</dt>
            <dd>
              <code>{item.key}</code>
            </dd>
          </div>
          {rows.map(
            ([label, values]) =>
              values.length > 0 && (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>
                    {values.map((value, index) => (
                      <div key={index}>
                        <code>{value}</code>
                      </div>
                    ))}
                  </dd>
                </div>
              ),
          )}
          {item.vector_score != null && (
            <div>
              <dt>Wording score</dt>
              <dd>{item.vector_score.toFixed(2)}</dd>
            </div>
          )}
        </dl>
      </Disclosure>
    </li>
  )
}

function BaselineRow({ item }: { item: VectorBaselineItem }) {
  const key = item.payload.key || String(item.id)
  return (
    <li>
      <div className="result-head">
        <strong>{item.payload.description || key}</strong>
        <span className="number muted small">Score {item.score.toFixed(2)}</span>
      </div>
      <div className="row-note">
        <code>{key}</code>
        {item.payload.origin && ` on ${item.payload.origin}`}
      </div>
    </li>
  )
}
