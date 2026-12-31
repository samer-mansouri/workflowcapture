import { useEffect, useRef, type ReactNode } from 'react'
import { hasNavigated } from '../lib/router'
import { Link } from './Link'

/**
 * Page title and actions. After a page change, focus moves to the heading so screen readers announce it.
 * On first load it stays at the top, so the skip link and navigation come first.
 */
export function PageHeader({
  title,
  documentTitle,
  description,
  parent,
  actions,
  children,
}: {
  title: ReactNode
  documentTitle?: string
  description?: ReactNode
  parent?: { href: string; label: string }
  actions?: ReactNode
  children?: ReactNode
}) {
  const heading = useRef<HTMLHeadingElement>(null)
  const name = documentTitle || (typeof title === 'string' ? title : '')
  useEffect(() => {
    document.title = name ? `${name} | WorkflowCapture` : 'WorkflowCapture'
  }, [name])
  useEffect(() => {
    if (!hasNavigated()) return
    if (document.activeElement === document.body || document.activeElement?.closest('nav, main')) {
      heading.current?.focus({ preventScroll: true })
    }
  }, [])
  return (
    <header className="page-header">
      {parent && (
        <Link className="page-parent" href={parent.href}>
          {parent.label}
        </Link>
      )}
      <div className="page-title-row">
        <div className="page-title">
          <h1 ref={heading} tabIndex={-1}>
            {title}
          </h1>
          {description && <p className="page-description">{description}</p>}
        </div>
        {actions && <div className="button-row">{actions}</div>}
      </div>
      {children}
    </header>
  )
}

export function Tabs({ label, items }: { label: string; items: Array<{ href: string; label: ReactNode; current: boolean }> }) {
  return (
    <nav className="tabs" aria-label={label}>
      {items.map((item) => (
        <Link key={item.href} href={item.href} aria-current={item.current ? 'page' : undefined}>
          {item.label}
        </Link>
      ))}
    </nav>
  )
}

export function Facts({ items }: { items: Array<{ label: string; value: ReactNode } | null | false> }) {
  return (
    <dl className="facts">
      {items.map(
        (item) =>
          item && (
            <div key={item.label}>
              <dt>{item.label}</dt>
              <dd>{item.value}</dd>
            </div>
          ),
      )}
    </dl>
  )
}

export function Section({
  title,
  aside,
  children,
  id,
}: {
  title: string
  aside?: ReactNode
  children: ReactNode
  id?: string
}) {
  return (
    <section className="section" aria-labelledby={id}>
      <div className="section-heading">
        <h2 id={id}>{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  )
}
