import type { Fragment as TextFragment } from '../lib/describe'
import { humanize } from '../lib/format'

/** A step or condition as a sentence, with parameters and page elements set apart. */
export function Sentence({ fragments }: { fragments: TextFragment[] }) {
  return (
    <>
      {fragments.map((fragment, index) =>
        fragment.type ? (
          <span key={index} className={`term term-${fragment.type}`}>
            {fragment.text}
          </span>
        ) : (
          <span key={index}>{fragment.text}</span>
        ),
      )}
    </>
  )
}

export function ValueList({
  items,
  columns = false,
}: {
  columns?: boolean
  items: Array<{ name: string; value: unknown; hidden?: boolean; changed?: boolean }>
}) {
  return (
    <dl className={columns ? 'values values-columns' : 'values'}>
      {items.map((item) => (
        <div key={item.name} className={item.changed ? 'changed' : undefined}>
          <dt>{humanize(item.name)}</dt>
          <dd>
            {item.hidden ? (
              <span className="muted">Hidden</span>
            ) : item.value === null || item.value === undefined || item.value === '' ? (
              <span className="muted">{item.value === '' ? 'Left blank' : 'Not set'}</span>
            ) : (
              <span className="value">{typeof item.value === 'object' ? JSON.stringify(item.value) : String(item.value)}</span>
            )}
          </dd>
        </div>
      ))}
    </dl>
  )
}
