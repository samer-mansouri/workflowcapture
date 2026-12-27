import { useMemo, useState } from 'react'
import { formatDateTime } from '../api'
import type { Action, Parameter, Workflow } from '../types'

type DiffStatus = 'added' | 'removed' | 'changed' | 'unchanged'

type FieldDiff = {
  field: string
  before: string
  after: string
  status: DiffStatus
}

function stableJson(value: unknown): string {
  return JSON.stringify(value ?? null)
}

function compareParameters(
  left: Record<string, Parameter> = {},
  right: Record<string, Parameter> = {},
): Array<{ name: string; status: DiffStatus; before?: Parameter; after?: Parameter }> {
  const names = Array.from(new Set([...Object.keys(left), ...Object.keys(right)]))
  return names.map((name) => {
    const a = left[name]
    const b = right[name]
    if (!a && b) return { name, status: 'added', after: b }
    if (a && !b) return { name, status: 'removed', before: a }
    if (stableJson(a) !== stableJson(b)) return { name, status: 'changed', before: a, after: b }
    return { name, status: 'unchanged', before: a, after: b }
  })
}

function describeAction(action: Action): string {
  const parts = [action.kind]
  if (action.url) parts.push(`url=${action.url}`)
  if (action.value !== undefined && action.value !== null) parts.push(`value=${String(action.value)}`)
  if (action.output) parts.push(`output=${action.output}`)
  if (action.selectors?.length) {
    parts.push(
      `selectors=[${action.selectors
        .map((s) => (s.role ? `${s.kind}:${s.role}:${s.value}` : `${s.kind}:${s.value}`))
        .join(', ')}]`,
    )
  }
  return parts.join(' · ')
}

function compareActions(left: Action[] = [], right: Action[] = []) {
  const leftMap = new Map(left.map((a, idx) => [a.id, { action: a, index: idx }]))
  const rightMap = new Map(right.map((a, idx) => [a.id, { action: a, index: idx }]))
  const ids = Array.from(new Set([...left.map((a) => a.id), ...right.map((a) => a.id)]))

  return ids.map((id) => {
    const a = leftMap.get(id)
    const b = rightMap.get(id)
    if (!a && b) {
      return { id, status: 'added' as DiffStatus, before: null, after: b.action, moved: false }
    }
    if (a && !b) {
      return { id, status: 'removed' as DiffStatus, before: a.action, after: null, moved: false }
    }
    if (!a || !b) {
      return { id, status: 'unchanged' as DiffStatus, before: null, after: null, moved: false }
    }
    const moved = a.index !== b.index
    const changed = stableJson(a.action) !== stableJson(b.action) || moved
    return {
      id,
      status: (changed ? 'changed' : 'unchanged') as DiffStatus,
      before: a.action,
      after: b.action,
      moved,
    }
  })
}

export function VersionCompare({ versions }: { versions: Workflow[] }) {
  const sorted = useMemo(() => [...versions].sort((a, b) => b.version - a.version), [versions])
  const [leftVersion, setLeftVersion] = useState<number>(() => sorted[1]?.version ?? sorted[0]?.version ?? 1)
  const [rightVersion, setRightVersion] = useState<number>(() => sorted[0]?.version ?? 1)

  if (sorted.length < 2) {
    return (
      <section className="panel">
        <h2>Compare versions</h2>
        <p className="muted">Save at least two versions to compare metadata, parameters, and steps.</p>
      </section>
    )
  }

  const left = sorted.find((v) => v.version === leftVersion) ?? sorted[1]
  const right = sorted.find((v) => v.version === rightVersion) ?? sorted[0]

  const metadataDiffs: FieldDiff[] = [
    {
      field: 'name',
      before: left.definition.name,
      after: right.definition.name,
      status: left.definition.name === right.definition.name ? 'unchanged' : 'changed',
    },
    {
      field: 'objective',
      before: left.definition.objective,
      after: right.definition.objective,
      status: left.definition.objective === right.definition.objective ? 'unchanged' : 'changed',
    },
    {
      field: 'risk',
      before: left.definition.risk,
      after: right.definition.risk,
      status: left.definition.risk === right.definition.risk ? 'unchanged' : 'changed',
    },
    {
      field: 'review_required',
      before: String(left.definition.review_required),
      after: String(right.definition.review_required),
      status:
        left.definition.review_required === right.definition.review_required ? 'unchanged' : 'changed',
    },
    {
      field: 'outputs',
      before: (left.definition.outputs || []).join(', ') || 'none',
      after: (right.definition.outputs || []).join(', ') || 'none',
      status:
        stableJson(left.definition.outputs || []) === stableJson(right.definition.outputs || [])
          ? 'unchanged'
          : 'changed',
    },
  ]

  const paramDiffs = compareParameters(left.definition.parameters, right.definition.parameters)
  const actionDiffs = compareActions(left.definition.actions, right.definition.actions)

  return (
    <section className="panel compare-panel">
      <div className="panel-heading">
        <div>
          <h2>Compare versions</h2>
          <p className="hint">Inspect metadata, parameter schema, and step differences between two versions.</p>
        </div>
        <div className="compare-selectors">
          <label>
            Base version
            <select
              value={left.version}
              onChange={(e) => setLeftVersion(Number(e.target.value))}
            >
              {sorted.map((item) => (
                <option key={`left-${item.version}`} value={item.version}>
                  v{item.version} · {formatDateTime(item.created_at)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Target version
            <select
              value={right.version}
              onChange={(e) => setRightVersion(Number(e.target.value))}
            >
              {sorted.map((item) => (
                <option key={`right-${item.version}`} value={item.version}>
                  v{item.version} · {formatDateTime(item.created_at)}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>

      <div className="diff-section">
        <h3>Metadata</h3>
        <div className="diff-list">
          {metadataDiffs.map((item) => (
            <div className={`diff-row ${item.status}`} key={item.field}>
              <span className={`diff-tag ${item.status}`}>{item.status}</span>
              <strong>{item.field}</strong>
              <span className="diff-values">
                {item.status === 'unchanged' ? (
                  item.after
                ) : (
                  <>
                    <del>{item.before}</del> → <ins>{item.after}</ins>
                  </>
                )}
              </span>
            </div>
          ))}
        </div>
      </div>

      <div className="diff-section">
        <h3>Parameters</h3>
        {paramDiffs.length === 0 ? (
          <p className="muted small">No parameters in either version.</p>
        ) : (
          <div className="diff-list">
            {paramDiffs.map((item) => (
              <div className={`diff-row ${item.status}`} key={item.name}>
                <span className={`diff-tag ${item.status}`}>{item.status}</span>
                <code>{item.name}</code>
                <span className="diff-values">
                  {item.before && (
                    <span className="muted">
                      v{left.version}: {item.before.type} ({item.before.required ? 'required' : 'optional'})
                    </span>
                  )}
                  {item.before && item.after && ' → '}
                  {item.after && (
                    <span>
                      v{right.version}: {item.after.type} ({item.after.required ? 'required' : 'optional'})
                    </span>
                  )}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="diff-section">
        <h3>Steps</h3>
        <div className="diff-list">
          {actionDiffs.map((item) => (
            <div className={`diff-row ${item.status}`} key={item.id}>
              <span className={`diff-tag ${item.status}`}>{item.status}</span>
              <code>{item.id}</code>
              <div className="diff-values">
                {item.before && (
                  <div className="small muted">
                    v{left.version}: {describeAction(item.before)}
                  </div>
                )}
                {item.after && item.status !== 'unchanged' && (
                  <div className="small">
                    v{right.version}: {describeAction(item.after)}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}
