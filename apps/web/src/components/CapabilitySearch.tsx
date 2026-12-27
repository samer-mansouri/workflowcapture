import { useState } from 'react'
import { apiJson, errorInfo } from '../api'
import type { CapabilitySearchResponse, Credentials } from '../types'
import { EmptyState, ErrorBox, LoadingState } from './EmptyState'

type CapabilitySearchProps = {
  credentials: Credentials
  onUnauthorized?: () => void
}

export function CapabilitySearch({ credentials, onUnauthorized }: CapabilitySearchProps) {
  const [query, setQuery] = useState('')
  const [origin, setOrigin] = useState('')
  const [limit, setLimit] = useState(5)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<ReturnType<typeof errorInfo> | null>(null)
  const [result, setResult] = useState<CapabilitySearchResponse | null>(null)

  async function search(event: React.FormEvent) {
    event.preventDefault()
    setLoading(true)
    setError(null)
    try {
      const params = new URLSearchParams({
        q: query,
        limit: String(limit),
      })
      if (origin.trim()) params.set('origin', origin.trim())
      const data = await apiJson<CapabilitySearchResponse>(
        `/v1/capabilities/search?${params.toString()}`,
        credentials,
      )
      setResult(data)
    } catch (cause) {
      setError(errorInfo(cause, 'Capability search failed'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">Knowledge &amp; GraphRAG</div>
          <h1>Capability search</h1>
          <p className="muted">
            Compare GraphRAG capability traversal with depth and provenance against the vector baseline.
          </p>
        </div>
      </div>

      <form className="panel filter-bar" onSubmit={search}>
        <label className="grow-field">
          Search query
          <input
            required
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="update company email"
          />
        </label>
        <label>
          Origin filter (optional)
          <input
            value={origin}
            onChange={(e) => setOrigin(e.target.value)}
            placeholder="http://127.0.0.1:18681"
          />
        </label>
        <label>
          Limit (1–10)
          <input
            type="number"
            min={1}
            max={10}
            value={limit}
            onChange={(e) => {
              const val = Number.parseInt(e.target.value, 10)
              setLimit(Number.isNaN(val) ? 5 : val)
            }}
          />
        </label>
        <div className="filter-actions">
          <button type="submit" className="primary" disabled={loading}>
            {loading ? 'Searching…' : 'Search capabilities'}
          </button>
        </div>
      </form>

      {error && (
        <ErrorBox
          text={error.message}
          category={error.category}
          validationErrors={error.validationErrors}
          action={
            error.category === 'unauthorized' && onUnauthorized ? (
              <button type="button" className="secondary small-btn" onClick={onUnauthorized}>
                Update credentials
              </button>
            ) : undefined
          }
        />
      )}

      {loading ? (
        <LoadingState label="Searching graph and vector index…" />
      ) : !result && !error ? (
        <EmptyState
          title="Search indexed capabilities"
          text="Enter a natural-language action query to compare graph results and vector baseline scores."
        />
      ) : result && result.items.length === 0 && result.vector_baseline.length === 0 ? (
        <EmptyState
          title="No matching capabilities"
          text={`No indexed capabilities matched "${result.query}". Save a workflow while knowledge indexing is enabled to populate the graph.`}
        />
      ) : result ? (
        <div className="capability-columns">
          <section className="panel">
            <div className="panel-heading">
              <h2>
                Graph results <span className="count">{result.items.length}</span>
              </h2>
              <span className="hint">Depth &amp; provenance</span>
            </div>
            {result.items.length === 0 ? (
              <p className="muted small">No graph results returned.</p>
            ) : (
              <div className="stack-list">
                {result.items.map((item) => (
                  <article className="subcard" key={item.key}>
                    <div className="list-card-top">
                      <strong>{item.action}</strong>
                      <div className="badge-row">
                        <span className="badge">depth {item.depth}</span>
                        <span className="badge">score {item.score.toFixed(2)}</span>
                        {item.vector_score != null && (
                          <span className="badge">vector {item.vector_score.toFixed(2)}</span>
                        )}
                      </div>
                    </div>
                    <p className="muted small">{item.description}</p>
                    <div className="hint">
                      Key: <code>{item.key}</code>
                      {item.origin ? ` · Origin: ${item.origin}` : ''}
                    </div>
                    <dl className="provenance-list">
                      <dt>Seed keys</dt>
                      <dd>
                        {item.provenance.seed_keys.length
                          ? item.provenance.seed_keys.map((k) => (
                              <code className="evidence" key={k}>
                                {k}
                              </code>
                            ))
                          : '—'}
                      </dd>
                      <dt>Prerequisites</dt>
                      <dd>
                        {item.provenance.prerequisites.length
                          ? item.provenance.prerequisites.map((p) => (
                              <span className="evidence" key={p}>
                                {p}
                              </span>
                            ))
                          : 'None'}
                      </dd>
                      <dt>References</dt>
                      <dd>
                        {item.provenance.references.length
                          ? item.provenance.references.map((r) => (
                              <span className="evidence" key={r}>
                                {r}
                              </span>
                            ))
                          : 'None'}
                      </dd>
                      <dt>Selectors</dt>
                      <dd>
                        {item.provenance.selectors.length
                          ? item.provenance.selectors.map((sel, idx) => (
                              <code className="evidence" key={idx}>
                                {sel.role ? `${sel.kind}(${sel.role}): ${sel.value}` : `${sel.kind}: ${sel.value}`}
                              </code>
                            ))
                          : 'None'}
                      </dd>
                    </dl>
                  </article>
                ))}
              </div>
            )}
          </section>

          <section className="panel">
            <div className="panel-heading">
              <h2>
                Vector baseline <span className="count">{result.vector_baseline.length}</span>
              </h2>
              <span className="hint">Dense similarity only</span>
            </div>
            {result.vector_baseline.length === 0 ? (
              <p className="muted small">No vector baseline entries returned.</p>
            ) : (
              <div className="stack-list">
                {result.vector_baseline.map((vec) => (
                  <article className="subcard" key={vec.id}>
                    <div className="list-card-top">
                      <code>{vec.payload.key || vec.id}</code>
                      <span className="badge">score {vec.score.toFixed(2)}</span>
                    </div>
                    {vec.payload.description && <p className="muted small">{vec.payload.description}</p>}
                    <div className="hint">
                      {vec.payload.origin ? `Origin: ${vec.payload.origin}` : 'No origin'}
                      {vec.payload.model ? ` · Model: ${vec.payload.model}` : ''}
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>
        </div>
      ) : null}
    </>
  )
}
